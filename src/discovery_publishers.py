"""Find public YouTube publishers and save explicit follows for the local profile."""
import json
import re
import tempfile
import threading
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from itertools import chain, islice, zip_longest
from dataclasses import asdict, dataclass, replace
from pathlib import Path

from publisher_articles import article_feed_url

CHANNEL_ID = re.compile(r"UC[A-Za-z0-9_-]{22}\Z")
FOLLOW_LIMIT = 20
SEARCH_LIMIT = 12
_LIST_LOCK = threading.Lock()


@dataclass(frozen=True)
class Publisher:
    channel_id: str
    name: str
    topic: str = "Other"
    article_feed: str = ""

    @property
    def url(self):
        if not CHANNEL_ID.fullmatch(self.channel_id):
            raise ValueError("Invalid YouTube channel ID.")
        return f"https://www.youtube.com/channel/{self.channel_id}"


def display_name(value):
    if not isinstance(value, str):
        return ""
    return " ".join("".join(c if not unicodedata.category(c).startswith("C") else " " for c in value).split())[:100]


def publisher_key(name):
    return "".join(c for c in unicodedata.normalize("NFKC", name).casefold() if c.isalnum())


def _topic(query):
    query = query.strip()
    if not 1 <= len(query) <= 120:
        raise ValueError("Enter a topic or publisher name, up to 120 characters.")
    return query


def _lookup(query, limit):
    from yt_dlp import YoutubeDL
    from yt_dlp.utils import DownloadError

    options = {"extract_flat": "in_playlist", "quiet": True, "no_warnings": True,
               "socket_timeout": 8, "retries": 0, "extractor_retries": 0,
               "playlistend": limit, "cachedir": False}
    try:
        with YoutubeDL(options) as downloader:
            result = downloader.extract_info(f"ytsearch{limit}:{query}", download=False) or {}
            return tuple(islice(result.get("entries") or (), limit))
    except DownloadError as error:
        raise RuntimeError("Publisher search is temporarily unavailable. Try again.") from error


def _pick(entries, limit, *, excluded_names=(), excluded_ids=(), excluded_handles=()):
    from youtube import unavailable_reason

    names = {publisher_key(name) for name in excluded_names}
    ids = set(excluded_ids)
    handles = {handle.casefold() for handle in excluded_handles if handle.startswith("@")}
    results = []
    for item in entries:
        if not isinstance(item, dict) or unavailable_reason(item):
            continue
        channel_id = item.get("channel_id") or ""
        if not isinstance(channel_id, str) or not CHANNEL_ID.fullmatch(channel_id):
            continue
        name = display_name(item.get("channel") or item.get("uploader"))
        handle = str(item.get("uploader_id") or "").casefold()
        if not name or channel_id in ids or publisher_key(name) in names or handle in handles:
            continue
        ids.add(channel_id)
        results.append(Publisher(channel_id, name))
        if len(results) >= limit:
            break
    return results


def discover_publishers(query, **exclusions):
    return _pick(_lookup(_topic(query), 30), SEARCH_LIMIT, **exclusions)


@dataclass(frozen=True)
class DeepPublisherResults:
    publishers: tuple[Publisher, ...]
    searches: int
    failures: int


def deep_discover_publishers(query, **exclusions):
    query = _topic(query)
    terms = query.casefold().split()
    variants = (query, *(f"{query} {suffix}" for suffix in
                         ("interviews", "documentaries", "analysis", "news")
                         if suffix not in terms))

    def lookup(variant):
        try:
            return _lookup(variant, 45)
        except RuntimeError:
            return None

    batches = []
    failures = 0
    # Interleave the ranked results so a dominant channel or one variant doesn't
    # fill the list before the other searches get represented.
    with ThreadPoolExecutor(max_workers=3) as pool:
        for batch in pool.map(lookup, variants):
            if batch is None:
                failures += 1
            else:
                batches.append(batch)
    if failures == len(variants):
        raise RuntimeError("YouTube couldn't complete any searches. Try again.")
    entries = chain.from_iterable(zip_longest(*batches))
    return DeepPublisherResults(tuple(_pick(entries, 40, **exclusions)), len(variants), failures)


def load_publishers(path):
    try:
        with Path(path).open(encoding="utf-8") as stream:
            text = stream.read(65_537)
    except FileNotFoundError:
        return ()
    if len(text) > 65_536:
        raise ValueError("The followed-publishers list is too large.")
    rows = json.loads(text)
    if not isinstance(rows, list) or len(rows) > FOLLOW_LIMIT:
        raise ValueError("The followed-publishers list is invalid.")
    results = []
    seen = set()
    for row in rows:
        if not isinstance(row, dict) or set(row) not in ({"channel_id", "name", "topic"},
                                                          {"channel_id", "name", "topic", "article_feed"}):
            raise ValueError("The followed-publishers list is invalid.")
        item = Publisher(**row)
        if (not isinstance(item.channel_id, str) or not CHANNEL_ID.fullmatch(item.channel_id)
                or not display_name(item.name) or not isinstance(item.topic, str)
                or len(item.topic) > 70 or item.channel_id in seen):
            raise ValueError("The followed-publishers list is invalid.")
        seen.add(item.channel_id)
        results.append(Publisher(item.channel_id, display_name(item.name), item.topic, article_feed_url(item.article_feed)))
    return tuple(results)


def update_publishers(path, *, follow=None, remove=None, articles=None):
    path = Path(path)
    with _LIST_LOCK:
        items = load_publishers(path)
        if follow is not None:
            follow.url  # Never persist a channel that can't produce a valid canonical URL.
            if not display_name(follow.name) or not isinstance(follow.topic, str) or len(follow.topic) > 70:
                raise ValueError("This publisher is missing a valid name or topic.")
            if any(item.channel_id == follow.channel_id for item in items):
                return items
            if len(items) >= FOLLOW_LIMIT:
                raise ValueError("You already follow 20 publishers. Unfollow one to add another.")
            items = (*items, replace(follow, article_feed=article_feed_url(follow.article_feed)))
        elif remove is not None:
            items = tuple(item for item in items if item.channel_id != remove)
        elif articles is not None:
            channel_id, feed = articles
            if not any(item.channel_id == channel_id for item in items):
                raise ValueError("Follow the publisher before adding its article feed.")
            url = article_feed_url(feed)
            items = tuple(replace(item, article_feed=url) if item.channel_id == channel_id else item
                          for item in items)
        else:
            return items
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                         delete=False) as output:
            temp = Path(output.name)
            json.dump([asdict(item) for item in items], output, ensure_ascii=False)
        try:
            temp.replace(path)
        finally:
            temp.unlink(missing_ok=True)
        return items
