from feeds import ANCIENT_PHILOSOPHY, ANCIENT_SOCIETIES, Story, VIDEO_ARCHIVES, collect_video_catalog, fetch_archive

import unittest
from unittest.mock import patch

import requests

from feeds import FEEDS, collect_feeds, group_stories, parse_feed, recording_link


class FeedTest(unittest.TestCase):
    def test_combines_related_stories_and_retains_recording(self):
        rss = b"""<rss><channel><item><title>First telescope images released</title>
        <link>https://news.example/story</link><pubDate>Sun, 06 Dec 2026 16:00:00 GMT</pubDate>
        </item><item><title>Skip</title><link>javascript:alert(1)</link></item></channel></rss>"""
        atom = b"""<feed xmlns="http://www.w3.org/2005/Atom"><entry>
        <title>First telescope images released</title><updated>2026-12-06T15:00:00Z</updated>
        <link href="https://science.example/story"/>
        <link rel="enclosure" type="video/mp4" href="https://science.example/recording"/>
        </entry></feed>"""
        items = parse_feed(rss, "News", "Science", "https://news.example/")
        items += parse_feed(atom, "Science", "Science", "https://science.example/")
        grouped = group_stories(items)
        self.assertEqual(len(grouped), 1)
        self.assertEqual(grouped[0].url, "https://news.example/story")
        self.assertEqual(grouped[0].recording, "https://science.example/recording")
        self.assertEqual(grouped[0].related, (("Science", "https://science.example/story"),))

    @patch("feeds.fetch_feed")
    def test_hosted_feeds_omit_pbs_and_keep_working_sources_on_failure(self, fetch):
        def load(source):
            if source == "NASA":
                raise requests.ConnectionError()
            return []

        fetch.side_effect = load
        self.assertEqual(collect_feeds(include_pbs=False), ([], ["NASA"]))
        self.assertNotIn("PBS NewsHour", [call.args[0] for call in fetch.call_args_list])

    def test_official_video_channel_atom_entry(self):
        atom = b"""<feed xmlns="http://www.w3.org/2005/Atom"><entry>
        <title>Recorded interview</title>
        <link rel="alternate" href="https://www.youtube.com/watch?v=aBcDeFg1234"/>
        <published>2026-12-06T15:00:00Z</published>
        <media:group xmlns:media="http://search.yahoo.com/mrss/">
          <media:thumbnail url="https://i.ytimg.com/vi/aBcDeFg1234/hqdefault.jpg"/>
          <media:community><media:statistics views="1500"/></media:community>
        </media:group></entry></feed>"""
        topic, url = FEEDS["DW News"]
        story, = parse_feed(atom, "DW News", topic, url)
        self.assertEqual(story.recording, "https://www.youtube.com/watch?v=aBcDeFg1234")
        self.assertEqual(story.thumbnail, "https://i.ytimg.com/vi/aBcDeFg1234/hqdefault.jpg")
        self.assertEqual(story.view_count, 1500)

    @patch("feeds.requests.get")
    def test_snapshot_uses_an_article_preview_only_from_its_publisher(self, get):
        from feeds import snapshot_details

        response = get.return_value.__enter__.return_value
        response.status_code = 200
        response.headers = {"Content-Type": "text/html; charset=utf-8"}
        response.iter_content.return_value = [b'<head><meta property="og:image" content="/photo.jpg"></head>']
        trusted = Story("First", "https://www.nasa.gov/news-release/story", "NASA", "Science", None)
        external = Story("Second", "https://example.com/story", "NASA", "Science", None)
        first, second = snapshot_details([trusted, external])
        self.assertEqual(first.thumbnail, "https://www.nasa.gov/photo.jpg")
        self.assertEqual(second.thumbnail, "")
        self.assertEqual(get.call_count, 1)

    def test_recognizes_twitch_vods_and_rumble_but_not_live_channels(self):
        for url in ("https://www.twitch.tv/videos/123456",
                    "https://rumble.com/vabc123-example.html"):
            self.assertEqual(recording_link(url), url)
        self.assertEqual(recording_link("https://www.twitch.tv/example"), "")

    def test_reads_beyond_25_entries(self):
        entries = "".join(f"<item><title>Story {i}</title><link>https://example.org/{i}</link></item>"
                          for i in range(40))
        rss = f"<rss><channel>{entries}</channel></rss>"
        self.assertEqual(len(parse_feed(rss, "News", "Politics", "https://example.org/")), 40)

    @patch("yt_dlp.YoutubeDL")
    def test_kick_archive_returns_only_public_recordings(self, downloader):
        url = "https://kick.com/myrongainesx/videos/01a2508d-9de0-7ce6-9529-7c99e1445aa7"
        extractor = downloader.return_value.__enter__.return_value.extract_info
        extractor.return_value = {"entries": [
            {"title": "Public replay", "url": url + "#__youtubedl_smuggle=metadata", "availability": "public"},
            {"title": "Live channel", "url": "https://kick.com/myrongainesx"},
            {"title": "Subscribers only", "url": url, "availability": "subscriber_only"},
        ]}
        source = "MyronGainesX (Kick)"
        stories = fetch_archive(source, *VIDEO_ARCHIVES[source])
        extractor.assert_called_once_with("https://kick.com/myrongainesx/videos", download=False)
        self.assertEqual([(story.title, story.recording) for story in stories], [("Public replay", url)])

    @patch("feeds.fetch_feed")
    def test_recording_filter_checks_the_entire_feed_and_requires_video_on_the_article(self, fetch):
        text_items = "".join(
            f"<item><title>Text article</title><link>https://news.example/{index}</link></item>"
            for index in range(30)
        )
        payload = f"""<rss><channel>{text_items}
          <item><title>Text article</title><link>https://news.example/with-video</link>
          <description><![CDATA[<video><source src="/footage"></video>]]></description></item>
          <item><title>Audio article</title><link>https://news.example/audio</link>
          <enclosure type="audio/mpeg" url="https://news.example/listen"/></item>
          </channel></rss>"""
        fetch.side_effect = lambda source: (
            parse_feed(payload, source, "Science", "https://news.example/") if source == "NASA" else []
        )
        stories, _ = collect_feeds(include_pbs=False, recordings_only=True)
        self.assertEqual([story.url for story in stories], ["https://news.example/with-video"])
        self.assertEqual(stories[0].recording, "https://news.example/footage")

    @patch("feeds.fetch_archive")
    @patch("feeds.collect_feeds")
    def test_catalog_keeps_the_article_when_its_recording_appears_in_the_archive(self, feeds, archive):
        recording = "https://www.youtube.com/watch?v=Lbnb_HZP9io"
        article = Story("Article", "https://news.example/story", "NASA", "Science", None, recording)
        feeds.return_value = ([article], [])
        archive.side_effect = lambda source, *_: (
            [Story("Archive video", recording, source, "Science", None, recording)] if source == "NASA" else []
        )
        stories, _, _ = collect_video_catalog(include_pbs=False)
        self.assertEqual(stories, [article])
        self.assertNotIn("PBS NewsHour", [call.args[0] for call in archive.call_args_list])

    @patch("feeds.fetch_archive")
    @patch("feeds.collect_feeds", return_value=([], []))
    def test_catalog_retains_both_history_focuses_for_a_shared_recording(self, feeds, archive):
        recording = "https://www.youtube.com/watch?v=Lbnb_HZP9io"

        def load(source, topic, channel, tags):
            return [Story("Old Norse poem", recording, source, topic, None, recording, history_tags=tags)] if (
                source == "Jackson Crawford"
            ) else []

        archive.side_effect = load
        stories, _, _ = collect_video_catalog(include_pbs=False)
        self.assertEqual(len(stories), 1)
        self.assertIn(ANCIENT_SOCIETIES, stories[0].history_tags)
        self.assertIn(ANCIENT_PHILOSOPHY, stories[0].history_tags)


import unittest


class ArchiveIndexTest(unittest.TestCase):
    def test_seed_and_partials_are_immediate_then_refresh_keeps_last_good(self):
        from threading import Event
        from time import monotonic, sleep
        from feeds import ArchiveIndex

        seen, release, partial_ready = Event(), Event(), Event()
        seed = Story("Cached feed", "https://example.org/seed", "Example", "Other", None,
                     "https://example.org/seed")
        partial = Story("First response", "https://example.org/partial", "Example", "Other", None,
                        "https://example.org/partial")
        full = Story("Archive result", "https://example.org/final", "Example", "Other", None,
                     "https://example.org/final")
        calls = []
        def collect(*, include_pbs, followed, on_progress):
            calls.append(followed)
            on_progress(([partial], [], []))
            partial_ready.set()
            if not release.wait(2):
                raise RuntimeError("Test did not release background scan")
            seen.set()
            return [full], [], []

        index = ArchiveIndex(collect)
        try:
            result, loading, _, _ = index.get(True, (), seed=[seed])
            self.assertTrue(loading)
            self.assertEqual(result[0], [seed])
            self.assertTrue(partial_ready.wait(1))
            self.assertEqual(index.peek(True, ())[0][0], [seed, partial])
            index.get(True, ())
            self.assertEqual(len(calls), 1)
            release.set()
            deadline = monotonic() + 2
            while index.peek(True, ())[1] and monotonic() < deadline:
                sleep(.01)
            self.assertTrue(seen.is_set())
            self.assertEqual(index.get(True, ())[0][0], [full])
            release.clear()
            self.assertEqual(index.get(True, (), refresh=True)[0][0], [full])
            self.assertTrue(index.peek(True, ())[1])
        finally:
            release.set()
            index.executor.shutdown(wait=True)
