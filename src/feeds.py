"""Keyless discovery from publisher feeds and video archives."""

import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from itertools import zip_longest
from urllib.parse import urljoin, urlsplit
from threading import Lock
from time import monotonic
from xml.etree import ElementTree as ET

import requests

from publisher_articles import read_article_feed
from youtube import add_engagement_counts, link_thumbnail, unavailable_reason, video_id, youtube_url

FEEDS = {
    "NASA": ("Science & environment", "https://www.nasa.gov/news-release/feed/"),
    "Federal Reserve": ("Economics", "https://www.federalreserve.gov/feeds/press_all.xml"),
    "Bureau of Labor Statistics": ("Economics", "https://www.bls.gov/feed/bls_latest.rss"),
    "U.S. Census Bureau": ("Politics & society", "https://www.census.gov/newsroom/press-releases/by-year.xml"),
    "arXiv Astrophysics": ("Science & environment", "https://rss.arxiv.org/rss/astro-ph"),
    "PBS NewsHour": ("Politics & society", "https://www.pbs.org/newshour/feeds/rss/headlines"),
}
# Official YouTube channel upload feeds supply fresh video links without an API key.
for name, channel in {
    "DW News": "UCknLrEdhRCp1aegoMqRaCZg",
    "FRANCE 24 English": "UCQfwfsi5VrQ8yKZ-UWmAEFg",
    "Al Jazeera English": "UCNye-wNBqNL5ZzHSJj3l8Bg",
    "Fox News": "UCXIJgqnII2ZOINSWNOGFThA",
    "Sky News Australia": "UCO0akufu9MOzyz3nvGIXAAw",
    "ReasonTV": "UC0uVZd8N7FfIZnPu0y7o95A",
}.items():
    FEEDS[name] = (
        "Politics & society",
        f"https://www.youtube.com/feeds/videos.xml?channel_id={channel}",
    )

TOPICS = ("Economics", "Science & environment", "Politics & society", "Christianity", "History")
ANCIENT_SOCIETIES = "Ancient societies, culture & religion"
ANCIENT_PHILOSOPHY = "Ancient philosophy"
HISTORY_FOCUSES = (ANCIENT_SOCIETIES, ANCIENT_PHILOSOPHY)
RIGHT_LEANING_ARCHIVES = {
    "Fox News": "@FoxNews",
    "New York Post": "@nypost",
    "Daily Wire News": "@DailyWireNews",
    "Washington Examiner": "@WashingtonExaminer",
    "National Review": "@nationalreview",
    "Newsmax": "@NewsmaxTV",
    "The Telegraph": "@telegraph",
    "BlazeTV": "@BlazeTV",
    "Breitbart News": "@BreitbartNews",
    "CBN News": "@CBNnewsonline",
    "The Daily Caller": "@DailyCaller",
    "Fox Business": "@FoxBusiness",
    "One America News Network": "@OANN",
    "The Washington Times": "@WashingtonTimes",
    "MyronGainesX (Kick)": "https://kick.com/myrongainesx/videos",
    "True Conservative Minutes (Kick)": "https://kick.com/true-conservative-minutes/videos",
}
VIDEO_ARCHIVES = {
    "Federal Reserve": ("Economics", "@federalreserve"),
    "International Monetary Fund": ("Economics", "@IMF"),
    "World Bank": ("Economics", "@WorldBankGroup"),
    "OECD": ("Economics", "@OECD"),
    "European Central Bank": ("Economics", "@ecbeuro"),
    "Bank of England": ("Economics", "@bankofenglanduk"),
    "NASA": ("Science & environment", "@NASA"),
    "NASA Jet Propulsion Laboratory": ("Science & environment", "@NASAJPL"),
    "NOAA": ("Science & environment", "@noaa"),
    "U.S. Geological Survey": ("Science & environment", "@usgs"),
    "European Space Agency": ("Science & environment", "@EuropeanSpaceAgency"),
    "National Science Foundation": ("Science & environment", "@NSFScience"),
    "Fermilab": ("Science & environment", "@fermilab"),
    "C-SPAN": ("Politics & society", "@CSPAN"),
    "United Nations": ("Politics & society", "@UnitedNations"),
    "UK Parliament": ("Politics & society", "@ukparliament"),
    "European Parliament": ("Politics & society", "@EuropeanParliament"),
    "Associated Press": ("Politics & society", "@AssociatedPress"),
    "Reuters": ("Politics & society", "@Reuters"),
    "PBS NewsHour": ("Politics & society", "@PBSNewsHour"),
    "The Church of England": ("Christianity", "@thechurchofengland"),
    "Ligonier Ministries": ("Christianity", "@ligonier"),
    "Vatican News – English": ("Christianity", "@VaticanNewsEN"),
    "Bishop Robert Barron": ("Christianity", "@BishopBarron"),
    "Ancient Faith": ("Christianity", "@AncientFaithMinistries"),
    "English Heritage": ("History", "@EnglishHeritage"),
    "American Battlefield Trust": ("History", "@AmericanBattlefieldTrust"),
    "Historic Royal Palaces": ("History", "@HistoricRoyalPalaces"),
    "George Washington's Mount Vernon": ("History", "@MountVernon"),
    "Epic History": ("History", "@EpicHistoryTV"),
    **{source: ("Politics & society", handle) for source, handle in RIGHT_LEANING_ARCHIVES.items()},
}
HISTORY_COLLECTIONS = (
    ("World History Encyclopedia", "PLRIPanKDxKpuxGEyggtKPqVlaRiOzNRCl", ANCIENT_SOCIETIES, "Egypt"),
    ("Dan Davis History", "PLUyGT3KDxwC-VGiGpeci5YUDlhIzXeuxj", ANCIENT_SOCIETIES, "Indo-European Bronze Age"),
    ("Open Yale Courses", "PL023BCE5134243987", ANCIENT_SOCIETIES, "Hellenic Greece"),
    ("History with Cy", "PLUx8354UG5yyCwKAnaWFM3q0XEEJoDS1G", ANCIENT_SOCIETIES, "Iran & Persia"),
    ("World History Encyclopedia", "PLRIPanKDxKpsj2W8KXMIf_A7p-WGQqGhf", ANCIENT_SOCIETIES, "India & Vedic culture"),
    ("History with Cy", "PLUx8354UG5yygZdEeuVy3MHdcbrv3jjgj", ANCIENT_SOCIETIES, "Ancient South Asia"),
    ("History with Cy", "PLUx8354UG5yyDPN5Ov8gUpCqejCGCeOX3", ANCIENT_SOCIETIES, "Anatolia & the Hittites"),
    ("World History Encyclopedia", "PLRIPanKDxKpt23JtCUEa7Cw787eohdqIP", ANCIENT_SOCIETIES, "Rome"),
    ("Religion for Breakfast", "PLHsXddZFR9AN33xa6RlSOUmK2YyP39yv1", ANCIENT_SOCIETIES, "Egyptian religion"),
    ("Dan Davis History", "PLWsBGZtLIh2A", ANCIENT_SOCIETIES, "European Iron Age"),
    ("Jackson Crawford", "PLATNGYBQ-TjqOIFzdVApjXXpWXOzZHKFp", ANCIENT_SOCIETIES, "Norse mythology"),
    ("Gregory B. Sadler", "PL4gvlOxpKKIgFa0Y2YH-2-AJvo-1yJZaf", ANCIENT_PHILOSOPHY, "Hellenic Greek philosophy"),
    ("Gregory B. Sadler", "PL4gvlOxpKKIhd71R7RHALUFivy2YW9t77", ANCIENT_PHILOSOPHY, "Roman Stoicism"),
    ("Gregory B. Sadler", "PL4gvlOxpKKIjMVHefdVn1l6pjb0lN5LcF", ANCIENT_PHILOSOPHY, "Roman Stoicism"),
    ("Jackson Crawford", "PLATNGYBQ-TjoebKs_c9yuO6IriXce77Lw", ANCIENT_PHILOSOPHY, "Nordic Norse wisdom"),
    ("Celtic Source", "PLZpk-Q8VvzEiWF368P635XgUXX_-EpTE3", ANCIENT_PHILOSOPHY, "Celtic traditions"),
    ("Scott T. Shell", "PL3zSn4SqGuXYrRcjkokYi2LGXjueGUpbz", ANCIENT_PHILOSOPHY, "Continental Germanic beliefs"),
    ("Scott T. Shell", "PL3zSn4SqGuXZnWyjxcWE5hSBDrM7E6jFX", ANCIENT_PHILOSOPHY, "Germanic folklore"),
)
ARCHIVE_SIZE = 150
FEED_BYTES = 2_000_000
MEDIA = "{http://search.yahoo.com/mrss/}"
ATOM = "{http://www.w3.org/2005/Atom}"


@dataclass(frozen=True)
class Story:
    title: str
    url: str
    source: str
    topic: str
    published: datetime | None
    recording: str = ""
    related: tuple[tuple[str, str], ...] = ()
    history_tags: tuple[str, ...] = ()
    thumbnail: str = ""
    view_count: int | None = None
    like_count: int | None = None
    followed: bool = False


class FeedLinks(HTMLParser):
    def __init__(self):
        super().__init__()
        self.urls = []
        self.video_urls = []
        self.images = []
        self.in_video = False

    def handle_starttag(self, tag, attributes):
        if tag == "video":
            self.in_video = True
        attribute = {"a": "href", "iframe": "src", "video": "src", "source": "src"}.get(tag)
        attrs = dict(attributes)
        image = attrs.get("data-src") or attrs.get("src") if tag == "img" else None
        if tag == "video":
            image = attrs.get("poster")
        if image:
            self.images.append(image)
        if attribute and (value := attrs.get(attribute)):
            media_type = attrs.get("type") or ""
            if tag == "video" or (tag == "source" and (
                media_type.startswith("video/") or (self.in_video and not media_type.startswith("audio/"))
            )):
                self.video_urls.append(value)
            else:
                self.urls.append(value)

    def handle_endtag(self, tag):
        if tag == "video":
            self.in_video = False


def public_link(base, value):
    try:
        url = urlsplit(urljoin(base, value))
        if url.scheme in {"http", "https"} and url.hostname and url.username is None and not url.port:
            return url._replace(fragment="").geturl()
    except ValueError:
        pass
    return ""


def recording_link(url):
    if not url:
        return ""
    parts = urlsplit(url)
    try:
        if parts.hostname in {"youtube-nocookie.com", "www.youtube-nocookie.com"}:
            url = parts._replace(netloc="www.youtube.com").geturl()
        identifier = video_id(url)
    except ValueError:
        identifier = None
    if identifier:
        return youtube_url(identifier)
    patterns = {
        "vimeo.com": r"/\d+/?", "player.vimeo.com": r"/video/\d+/?",
        "rumble.com": r"/v[\w-]+\.html/?", "www.rumble.com": r"/v[\w-]+\.html/?",
        "twitch.tv": r"/videos/[0-9]+/?", "www.twitch.tv": r"/videos/[0-9]+/?",
        "www.pbs.org": r"/video/[\w-]+/?",
        "kick.com": r"/[\w-]+/videos/[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}/?",
    }
    pattern = patterns.get(parts.hostname)
    if parts.path.lower().endswith((".mp4", ".webm", ".m4v", ".mov", ".m3u8")) or (
        pattern and re.fullmatch(pattern, parts.path)
    ):
        return url
    return ""


def published_date(value):
    try:
        try:
            moment = datetime.fromisoformat(value)
        except ValueError:
            moment = parsedate_to_datetime(value)
        return (moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)).astimezone(timezone.utc)
    except (ValueError, TypeError, OverflowError):
        return None


def parse_feed(payload, source, topic, base):
    root = ET.fromstring(payload)
    if root.tag == "rss":
        entries = root.findall("./channel/item")
    elif root.tag == f"{ATOM}feed":
        entries = root.findall(f"{ATOM}entry")
    else:
        raise ValueError("Unsupported feed format")
    stories = []
    for item in entries:
        title = (item.findtext("title") or item.findtext(f"{ATOM}title") or "").strip()
        atom_links = item.findall(f"{ATOM}link")
        atom_url = next((link.get("href", "") for link in atom_links
                         if link.get("rel", "alternate") == "alternate"), "")
        url = public_link(base, item.findtext("link") or atom_url)
        if not title or not url:
            continue
        links = FeedLinks()
        for field in ("description", "{http://purl.org/rss/1.0/modules/content/}encoded",
                      f"{ATOM}summary", f"{ATOM}content"):
            links.feed(item.findtext(field, ""))
        media = item.findall("enclosure") + item.findall(f".//{MEDIA}content")
        enclosure_urls = [node.get("url", "") for node in media
                          if node.get("type", "").startswith("video/") or node.get("medium") == "video"]
        enclosure_urls.extend(node.get("href", "") for node in atom_links
                              if node.get("rel") == "enclosure" and node.get("type", "").startswith("video/"))
        enclosure_urls.extend(links.video_urls)
        players = [node.get("url", "") for node in item.findall(f".//{MEDIA}player")]
        recording = next((candidate for link in [url, *links.urls, *players]
                          if link and (candidate := recording_link(public_link(url, link)))), "")
        recording = next((recording_link(candidate) or candidate for link in enclosure_urls
                          if link and (candidate := public_link(url, link))), recording)
        date = item.findtext("pubDate") or item.findtext(f"{ATOM}published") or item.findtext(f"{ATOM}updated")
        images = [node.get("url", "") for node in item.findall(f".//{MEDIA}thumbnail")]
        images.extend(node.get("url", "") for node in media if
                      node.get("medium") == "image" or node.get("type", "").startswith("image/"))
        images.extend(link.get("href", "") for link in atom_links
                      if link.get("rel") == "enclosure" and link.get("type", "").startswith("image/"))
        images.extend([item.findtext("image/url", ""), *links.images])
        thumbnail = next((image for value in images if value
                          if (image := link_thumbnail(public_link(url, value)))), "")
        statistics = item.find(f".//{MEDIA}statistics")
        views = statistics.get("views", "") if statistics is not None else ""
        view_count = int(views) if len(views) <= 20 and views.isdecimal() else None
        stories.append(Story(title, url, source, topic, published_date(date), recording,
                             thumbnail=thumbnail, view_count=view_count))
    return stories


def fetch_feed(source):
    topic, url = FEEDS[source]
    return fetch_feed_url(source, topic, url)


def fetch_feed_url(source, topic, url):
    with requests.get(url, stream=True, timeout=(3, 6), allow_redirects=False,
                      headers={"User-Agent": "EzProp/1.0 feed reader"}) as response:
        if response.status_code != 200:
            raise ValueError(f"Feed returned HTTP {response.status_code}")
        payload = bytearray()
        for chunk in response.iter_content(64 * 1024):
            payload.extend(chunk)
            if len(payload) > FEED_BYTES:
                raise ValueError("Feed too large")
    return parse_feed(payload, source, topic, url)


def story_terms(title):
    return set(re.findall(r"[^\W\d_]+", title.casefold())) - {
        "a", "an", "the", "in", "at", "is", "for", "of", "on", "to", "and", "with",
    }


def matching_terms(terms, previous):
    common = len(terms & previous)
    return terms == previous or (common >= 5 and common / (len(terms) + len(previous) - common) >= .8)


def group_stories(stories):
    groups = []
    titles = []
    seen_urls = set()
    for story in sorted(stories, key=lambda item: item.published or datetime.min.replace(tzinfo=timezone.utc),
                        reverse=True):
        if story.url in seen_urls:
            continue
        seen_urls.add(story.url)
        terms = story_terms(story.title)
        match = next((index for index, previous in enumerate(titles)
                      if terms and groups[index].followed == story.followed and matching_terms(terms, previous)), None)
        if match is None:
            groups.append(story)
            titles.append(terms)
        else:
            existing = groups[match]
            same_recording = bool(story.recording) and story.recording == existing.recording
            use_related_video = story.recording and not existing.recording
            groups[match] = replace(
                existing,
                recording=existing.recording or story.recording,
                thumbnail=existing.thumbnail or story.thumbnail,
                view_count=story.view_count if use_related_video or (same_recording and existing.view_count is None)
                else existing.view_count,
                related=(*existing.related, (story.source, story.url)),
            )
    return groups


def collect_feeds(*, include_pbs, recordings_only=False):
    names = [source for source in FEEDS if include_pbs or source != "PBS NewsHour"]
    stories, unavailable = [], []
    with ThreadPoolExecutor(max_workers=len(names)) as pool:
        pending = {source: pool.submit(fetch_feed, source) for source in names}
        for source, future in pending.items():
            try:
                stories.extend(future.result())
            except (requests.RequestException, ET.ParseError, ValueError):
                unavailable.append(source)
    return group_stories(story for story in stories if story.recording or not recordings_only), unavailable


def followed_videos(item):
    # The URL always points to the verified YouTube channel ID, never to a search result URL.
    item.url
    rss = "https://www.youtube.com/feeds/videos.xml?channel_id=" + item.channel_id
    try:
        results = [story for story in fetch_feed_url(item.name, item.topic, rss)
                   if story.recording.startswith("https://www.youtube.com/watch?v=")]
        if results:
            return [replace(story, followed=True, url=story.recording, thumbnail="") for story in results[:12]]
    except (requests.RequestException, ET.ParseError, ValueError):
        pass
    return [replace(story, followed=True) for story in
            fetch_archive(item.name, item.topic, item.url + "/videos", limit=8)
            if story.recording.startswith("https://www.youtube.com/watch?v=")]


def followed_articles(item):
    base = urlsplit(item.article_feed)
    def publisher_host(host):
        return (host or "").removeprefix("www.").removeprefix("feeds.").removeprefix("rss.")
    stories = parse_feed(read_article_feed(item.article_feed), item.name, item.topic, item.article_feed)
    return [replace(story, followed=True, recording="", thumbnail="") for story in stories
            if urlsplit(story.url).scheme == "https"
            and publisher_host(urlsplit(story.url).hostname) == publisher_host(base.hostname)][:12]


def collect_followed_feeds(followed):
    from yt_dlp.utils import DownloadError
    if not followed:
        return [], []
    stories, unavailable = [], []
    with ThreadPoolExecutor(max_workers=min(8, len(followed) * 2)) as pool:
        pending = [(item.name + " videos", pool.submit(followed_videos, item)) for item in followed]
        pending += [(item.name + " articles", pool.submit(followed_articles, item))
                    for item in followed if item.article_feed]
        for source, future in pending:
            try:
                stories.extend(future.result())
            except (DownloadError, requests.RequestException, ET.ParseError, ValueError, OSError):
                unavailable.append(source)
    return stories, unavailable


def snapshot_selection(stories, *, recording, limit=3):
    available = [story for story in stories if bool(story.recording) == recording]
    selected = available[:limit]
    # Reserve one spot for new follows, even when preset sources post more often.
    if not any(story.followed for story in selected):
        followed = next((story for story in available if story.followed), None)
        if followed is not None:
            selected = [*selected[:limit-1], followed]
    return selected


class SocialImages(HTMLParser):
    def __init__(self):
        super().__init__()
        self.images = {}

    def handle_starttag(self, tag, attributes):
        if tag == "meta":
            attrs = dict(attributes)
            key = (attrs.get("property") or attrs.get("name") or "").casefold()
            if key in {"og:image", "og:image:secure_url", "twitter:image"} and attrs.get("content"):
                self.images.setdefault(key, attrs["content"])


def article_thumbnail(story):
    # Read preview metadata only from the publisher's own website.
    feed = FEEDS.get(story.source)
    article = urlsplit(story.url)
    if story.followed or not feed or article.scheme != "https":
        return ""
    feed_host = urlsplit(feed[1]).hostname
    if article.hostname not in {feed_host, feed_host.removeprefix("www.").removeprefix("rss.")}:
        return ""
    try:
        with requests.get(story.url, stream=True, timeout=(2, 4), allow_redirects=False,
                          headers={"User-Agent": "EzProp/1.0 feed reader"}) as response:
            if response.status_code != 200 or "text/html" not in response.headers.get("Content-Type", ""):
                return ""
            head = bytearray()
            for chunk in response.iter_content(8192):
                head.extend(chunk)
                if b"</head" in head.lower() or len(head) >= 128 * 1024:
                    break
    except requests.RequestException:
        return ""
    parser = SocialImages()
    parser.feed(head.decode("utf-8", errors="replace").split("</head", 1)[0])
    for key in ("og:image:secure_url", "og:image", "twitter:image"):
        value = parser.images.get(key)
        if value and (image := link_thumbnail(public_link(story.url, value))):
            return image
    return ""


def add_snapshot_details(story):
    if not story.recording:
        return story if story.thumbnail else replace(story, thumbnail=article_thumbnail(story))

    try:
        identifier = video_id(story.recording)
    except ValueError:
        return story

    counts = add_engagement_counts({"url": youtube_url(identifier)})
    return replace(
        story,
        thumbnail=link_thumbnail(None, identifier),
        view_count=counts.get("view_count", story.view_count),
        like_count=counts.get("like_count", story.like_count),
    )


def snapshot_details(stories):
    with ThreadPoolExecutor(max_workers=6) as pool:
        return list(pool.map(add_snapshot_details, stories))


def fetch_archive(source, topic, channel, history_tags=(), *, limit=ARCHIVE_SIZE):
    from yt_dlp import YoutubeDL

    archive_url = channel
    if channel.startswith("@"):
        archive_url = f"https://www.youtube.com/{channel}/videos"
    elif channel.startswith("PL"):
        archive_url = f"https://www.youtube.com/playlist?list={channel}"
    options = {
        "extract_flat": "in_playlist", "playlistend": limit,
        "quiet": True, "no_warnings": True, "socket_timeout": 6,
        "retries": 0, "extractor_retries": 0,
    }
    with YoutubeDL(options) as downloader:
        archive = downloader.extract_info(archive_url, download=False)
        stories = []
        for entry in (archive or {}).get("entries") or ():
            if not entry or unavailable_reason(entry):
                continue
            title = (entry.get("title") or "").strip()
            url = recording_link(public_link(archive_url, entry.get("url") or ""))
            if url and title and title not in {"[Deleted video]", "[Private video]"}:
                stories.append(Story(title, url, source, topic, None, url, history_tags=history_tags))
    return stories


def collect_video_catalog(*, include_pbs, followed=(), on_progress=None):
    from yt_dlp.utils import DownloadError

    sources = [(source, topic, channel, ()) for source, (topic, channel) in VIDEO_ARCHIVES.items()
               if include_pbs or source != "PBS NewsHour"]
    sources.extend((source, "History", channel, (focus, culture))
                   for source, channel, focus, culture in HISTORY_COLLECTIONS)
    archives = {}
    failures = {}
    stories, unavailable_feeds = [], []
    with ThreadPoolExecutor(max_workers=9) as pool:
        feed_task = pool.submit(collect_feeds, include_pbs=include_pbs, recordings_only=True)
        pending = {
            pool.submit(fetch_archive, source, topic, channel, tags): (index, source)
            for index, (source, topic, channel, tags) in enumerate(sources)
        }
        pending.update({
            pool.submit(fetch_archive, item.name, item.topic, item.url + "/videos", limit=30):
                (index, item.name)
            for index, item in enumerate(followed, len(sources))
        })
        for count, task in enumerate(as_completed((*pending, feed_task)), 1):
            if task is feed_task:
                stories, unavailable_feeds = task.result()
            else:
                index, source = pending[task]
                try:
                    archives[index] = task.result()
                except DownloadError:
                    failures[index] = source
            if on_progress and count < len(pending) + 1 and (count == 1 or count % 4 == 0):
                on_progress(merge_archive(stories, archives, unavailable_feeds, failures))
    return merge_archive(stories, archives, unavailable_feeds, failures)


def merge_archive(stories, archives, unavailable_feeds, failures):
    # Interleave publishers in upload order because flat archive entries don't consistently include dates.
    catalog = {}
    for story in stories:
        catalog.setdefault(story.recording, story)
    for batch in zip_longest(*(archives[index] for index in sorted(archives))):
        for story in batch:
            if story is not None:
                existing = catalog.setdefault(story.recording, story)
                if story.history_tags and existing is not story:
                    tags = tuple(dict.fromkeys((*existing.history_tags, *story.history_tags)))
                    catalog[story.recording] = replace(existing, history_tags=tags)
    return list(catalog.values()), unavailable_feeds, list(dict.fromkeys(failures[index] for index in sorted(failures)))

 
class ArchiveIndex:
    """Serve last good results immediately, with one bounded background scan per key."""

    def __init__(self, collector, ttl=1800):
        self.collector = collector
        self.ttl = ttl
        self.lock = Lock()
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="ezprop-archives")
        self.entries = {}

    def get(self, include_pbs, followed, seed=(), refresh=False):
        key = (include_pbs, tuple(followed))
        with self.lock:
            entry = self.entries.get(key)
            if entry is None:
                # Followed publishers are only available in the private local UI.
                # Bound the number of pending scans and retained snapshots.
                if len(self.entries) >= 8:
                    idle = next((k for k, v in self.entries.items() if not v["loading"]), None)
                    if idle is None:
                        return (list(seed), [], []), False, 0, True
                    del self.entries[idle]
                entry = self.entries[key] = dict(result=(list(seed), [], []), version=0, loading=False,
                                                  updated=None, complete=False, error=False)
            if (not entry["loading"] and (refresh or entry["updated"] is None
                    or monotonic() - entry["updated"] >= self.ttl)):
                entry["loading"] = True
                entry["error"] = False
                self.executor.submit(self._load, key, entry)
            return self._snapshot(entry)

    def peek(self, include_pbs, followed):
        with self.lock:
            entry = self.entries.get((include_pbs, tuple(followed)))
            return self._snapshot(entry) if entry else (([], [], []), False, 0, False)

    @staticmethod
    def _snapshot(entry):
        return entry["result"], entry["loading"], entry["version"], entry["error"]

    def _load(self, key, entry):
        include_pbs, followed = key

        def progress(result):
            with self.lock:
                if not entry["complete"] and result[0]:
                    existing, _, _ = entry["result"]
                    combined = {item.recording: item for item in existing}
                    combined.update((item.recording, item) for item in result[0])
                    entry["result"] = list(combined.values()), result[1], result[2]
                    entry["version"] += 1
        try:
            result = self.collector(include_pbs=include_pbs, followed=followed, on_progress=progress)
        except Exception:
            with self.lock:
                entry["error"] = True
        else:
            with self.lock:
                if result[0] or not entry["result"][0]:
                    entry["result"] = result
                else:
                    entry["result"] = entry["result"][0], result[1], result[2]
                entry["complete"] = True
        finally:
            with self.lock:
                entry["version"] += 1
                entry["loading"] = False
                entry["updated"] = monotonic()
