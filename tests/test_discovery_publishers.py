import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from discovery_publishers import Publisher, discover_publishers, load_publishers, update_publishers


class PublisherTest(unittest.TestCase):
    @patch("yt_dlp.YoutubeDL")
    def test_discovers_unique_public_channels_and_uses_only_canonical_links(self, downloader):
        extract = downloader.return_value.__enter__.return_value.extract_info
        channel = "UC" + "a" * 22
        extract.return_value = {"entries": [
            {"channel_id": channel, "channel": "Example News", "url": "https://example.com/unsafe"},
            {"channel_id": channel, "channel": "Duplicate"},
            {"channel_id": "UC" + "b" * 22, "channel": "Already followed"},
            {"channel_id": "UC" + "c" * 22, "channel": "Known archive", "uploader_id": "@known"},
            {"channel_id": "UC" + "d" * 22, "channel": "PBS News Hour"},
            {"channel_id": "UC" + "e" * 22, "channel": "Private", "availability": "private"},
            {"channel_id": "not-a-channel", "channel": "Invalid"},
            None,
        ]}
        one, = discover_publishers("  history  ", excluded_ids=("UC" + "b" * 22,),
                                   excluded_names=("PBS NewsHour",), excluded_handles=("@Known",))
        self.assertEqual(one.name, "Example News")
        self.assertEqual(one.url, f"https://www.youtube.com/channel/{channel}")
        extract.assert_called_once_with("ytsearch30:history", download=False)

    def test_follow_persists_without_duplicates_and_unfollow_is_local(self):
        channel = Publisher("UC" + "x" * 22, "Example publisher", "History")
        with tempfile.TemporaryDirectory() as tmp:
            file = Path(tmp) / "publishers.json"
            self.assertEqual(load_publishers(file), ())
            self.assertEqual(update_publishers(file, follow=channel), (channel,))
            self.assertEqual(update_publishers(file, follow=channel), (channel,))
            self.assertEqual(load_publishers(file), (channel,))
            update_publishers(file, remove=channel.channel_id)
            self.assertEqual(load_publishers(file), ())
            with self.assertRaises(ValueError):
                update_publishers(file, follow=Publisher("https://example.com", "Example"))
            self.assertEqual(load_publishers(file), ())

    def test_unreadable_list_is_not_overwritten(self):
        with tempfile.TemporaryDirectory() as tmp:
            file = Path(tmp) / "publishers.json"
            file.write_text("invalid", encoding="utf-8")
            with self.assertRaises(ValueError):
                update_publishers(file, follow=Publisher("UC" + "x" * 22, "Name"))
            self.assertEqual(file.read_text(encoding="utf-8"), "invalid")

    @patch("feeds.collect_feeds", return_value=([], []))
    @patch("feeds.fetch_archive", return_value=[])
    def test_followed_archives_are_fetched_through_the_verified_channel_id(self, fetch, _):
        from feeds import collect_video_catalog
        item = Publisher("UC" + "x" * 22, "New publisher", "History")
        collect_video_catalog(include_pbs=True, followed=(item,))
        calls = [call for call in fetch.call_args_list if call.args[0] == item.name]
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0].args, (item.name, "History", item.url + "/videos"))
        self.assertEqual(calls[0].kwargs, {"limit": 30})


class DeepPublisherTest(unittest.TestCase):
    @patch("discovery_publishers._lookup")
    def test_deep_search_interleaves_deduplicates_and_caps_work(self, lookup):
        from discovery_publishers import deep_discover_publishers
        duplicate = "UC" + "z" * 22
        def entries(query, limit):
            self.assertEqual(limit, 45)
            suffix = {"archaeology":"b","interviews":"i","documentaries":"d","analysis":"a","news":"n"}[query.split()[-1]]
            return [{"channel_id": duplicate, "channel": "Same channel"}] + [
                {"channel_id": f"UC{suffix}{i:021}", "channel": f"{suffix} channel {i}"} for i in range(45)
            ]
        lookup.side_effect = entries
        result = deep_discover_publishers("archaeology", excluded_ids=(duplicate,))
        self.assertEqual(result.searches, 5)
        self.assertEqual(result.failures, 0)
        self.assertEqual(lookup.call_count, 5)
        self.assertEqual(len(result.publishers), 40)
        self.assertEqual(len({item.channel_id for item in result.publishers}), 40)
        self.assertEqual({item.channel_id[2] for item in result.publishers[:5]}, set("bidan"))
        self.assertNotIn(duplicate, {item.channel_id for item in result.publishers})

    @patch("discovery_publishers._lookup")
    def test_deep_search_keeps_partial_results_and_surfaces_total_failure(self, lookup):
        from discovery_publishers import deep_discover_publishers
        def entries(query, _limit):
            if query == "archaeology news":
                return [{"channel_id": "UC" + "a" * 22, "channel": "Example publisher"}]
            raise RuntimeError("Provider temporarily unavailable")
        lookup.side_effect = entries
        result = deep_discover_publishers("archaeology")
        self.assertEqual((result.searches, result.failures, len(result.publishers)), (5, 4, 1))
        with self.assertRaises(RuntimeError):
            deep_discover_publishers("ocean")
        with self.assertRaises(ValueError):
            deep_discover_publishers("   ")

