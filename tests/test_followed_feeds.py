import socket
import unittest
from unittest.mock import patch

from discovery_publishers import Publisher
from feeds import Story, followed_articles, followed_videos, snapshot_selection
from publisher_articles import article_feed_url, read_article_feed


class FollowedFeedTest(unittest.TestCase):
    def setUp(self):
        self.pub = Publisher("UC" + "x" * 22, "New example", "History", "https://feeds.example.org/rss")

    @patch("feeds.fetch_archive")
    @patch("feeds.fetch_feed_url")
    def test_youtube_upload_feed_falls_back_without_inventing_dates(self, atom, archive):
        atom.return_value = []
        url = "https://www.youtube.com/watch?v=aBcDeFg1234"
        archive.return_value = [Story("Public recording", url, self.pub.name, "History", None, url)]
        story, = followed_videos(self.pub)
        self.assertTrue(story.followed)
        self.assertIsNone(story.published)
        self.assertEqual(story.recording, url)
        self.assertEqual(archive.call_args.kwargs["limit"], 8)

    @patch("feeds.read_article_feed")
    def test_public_article_reference_is_same_publisher_and_has_no_embeds(self, read):
        read.return_value = b"""<rss><channel>
          <item><title>Article</title><link>https://www.example.org/story</link>
          <enclosure url="https://example.org/file.mp4" type="video/mp4"/></item>
          <item><title>Offsite</title><link>https://other.example/story</link></item>
        </channel></rss>"""
        story, = followed_articles(self.pub)
        self.assertTrue(story.followed)
        self.assertEqual((story.title, story.recording, story.thumbnail), ("Article", "", ""))

    def test_snapshot_reserves_one_spot_without_expanding_the_grid(self):
        stories = [Story(f"Story {i}", f"https://example.org/{i}", "Pub", "History", None) for i in range(4)]
        stories.append(Story("Followed article", "https://example.org/followed", "Pub", "History", None,
                             followed=True))
        self.assertEqual([story.title for story in snapshot_selection(stories, recording=False)],
                         ["Story 0", "Story 1", "Followed article"])

    @patch("publisher_articles.HTTPSConnectionPool")
    @patch("publisher_articles.socket.getaddrinfo")
    def test_rss_binds_verified_ip_and_rejects_nonpublic_results(self, dns, pool):
        url = "https://feeds.example.org/rss"
        row = lambda address: (socket.AF_INET, socket.SOCK_STREAM, 6, "", (address, 443))
        dns.return_value = [row("127.0.0.1")]
        with self.assertRaises(ValueError):
            read_article_feed(url)
        pool.assert_not_called()
        dns.return_value = [row("1.1.1.1"), row("192.168.1.2")]
        with self.assertRaises(ValueError):
            read_article_feed(url)
        pool.assert_not_called()
        dns.return_value = [row("1.1.1.1")]
        response = pool.return_value.urlopen.return_value
        response.status = 200
        response.headers = {}
        response.read.return_value = b"<rss/>"
        self.assertEqual(read_article_feed(url), b"<rss/>")
        self.assertEqual(pool.call_args.args[0], "1.1.1.1")
        self.assertEqual(pool.call_args.kwargs["assert_hostname"], "feeds.example.org")
        self.assertFalse(pool.return_value.urlopen.call_args.kwargs["redirect"])
        response.read.return_value = b"<!DOCTYPE rss><rss/>"
        with self.assertRaises(ValueError):
            read_article_feed(url)
        response.status = 302
        with self.assertRaises(ValueError):
            read_article_feed(url)
        for invalid in ("http://example.org/rss", "https://example.org:8080/rss",
                        "https://localhost/rss", "https://user@example.org/feed"):
            with self.assertRaises(ValueError):
                article_feed_url(invalid)
