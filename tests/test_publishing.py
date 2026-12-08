
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import requests

from publishing import Buffer, DraftRejected, queue, save_destinations, save_review, submit_drafts


class PublishingTest(unittest.TestCase):
    def test_retry_skips_successes_and_uncertain_submissions(self):
        with tempfile.TemporaryDirectory() as directory:
            project = Path(directory)
            picks = [{"id": 1}, {"id": 2}]
            save_review(project, 1, "Approved", "Edited copy")
            save_review(project, 2, "Skipped", "Skipped copy")
            save_destinations(project, ["youtube", "instagram", "tiktok"])
            buffer = Mock(spec=Buffer)
            buffer.connected_channels.return_value = {
                "youtube": "yt", "instagram": "ig", "tiktok": "tt",
            }
            buffer.upload.return_value = "asset-id"
            buffer.draft.side_effect = [
                "yt-draft", DraftRejected("Fix settings"), requests.Timeout("Timed out"),
                "ig-draft",
            ]
            submit_drafts(project, picks, buffer, lambda _: None)
            rows = queue(project, picks)
            self.assertEqual([row["clip_id"] for row in rows], [1, 1, 1])
            self.assertEqual([row["copy"] for row in rows], ["Edited copy"] * 3)
            self.assertEqual([row["draft"]["status"] for row in rows],
                             ["Draft created", "Failed", "Check Buffer"])
            buffer.upload.assert_called_once()
            submit_drafts(project, picks, buffer, lambda _: None)
            self.assertEqual([call.args[0] for call in buffer.draft.call_args_list],
                             ["yt", "ig", "tt", "ig"])
            self.assertEqual(queue(project, picks)[1]["draft"]["id"], "ig-draft")

    def test_buffer_adapter_attaches_uploaded_video_to_a_draft(self):
        buffer = Buffer("test", "org", {"youtube": "channel"})
        with tempfile.TemporaryDirectory() as directory, patch("publishing.requests.post") as post:
            clip = Path(directory) / "clip.mp4"
            clip.write_bytes(b"video")

            def response(status, value):
                item = Mock(status_code=status)
                item.json.return_value = value
                return item

            post.side_effect = [
                response(200, {"data": {"channels": [{
                    "id": "channel", "service": "youtube",
                    "isDisconnected": False, "isLocked": False,
                }]}}),
                response(201, {"id": "asset", "type": "video", "status": "ready"}),
                response(200, {"data": {"createPost": {"post": {"id": "post", "status": "draft"}}}}),
            ]
            self.assertEqual(buffer.connected_channels(), {"youtube": "channel"})
            self.assertEqual(buffer.upload(clip), "asset")
            self.assertEqual(buffer.draft("channel", "youtube", "Caption", "asset"), "post")
            upload = post.call_args_list[1]
            self.assertEqual(upload.args[0], "https://uploads.buffer.com/uploads")
            self.assertEqual(upload.kwargs["headers"]["Upload-Length"], "5")
            payload = post.call_args_list[2].kwargs["json"]["variables"]["input"]
            self.assertTrue(payload["saveToDraft"])
            self.assertEqual(payload["assets"], [{"video": {"id": "asset"}}])
            self.assertEqual(payload["metadata"]["youtube"]["privacy"], "private")

    def test_queue_and_progress_keep_review_labels_with_a_speaker_exchange(self):
        with tempfile.TemporaryDirectory() as directory:
            project = Path(directory)
            picks = [{"id": 3, "speaker_exchange": True}, {"id": 1}, {"id": 2}]
            save_review(project, 3, "Approved", "Exchange")
            save_review(project, 1, "Skipped", "First ranked clip")
            save_review(project, 2, "Approved", "Second ranked clip")
            save_destinations(project, ["youtube"])
            buffer = Mock(spec=Buffer)
            buffer.connected_channels.return_value = {"youtube": "yt"}
            buffer.upload.return_value = "asset"
            buffer.draft.side_effect = ["exchange-draft", "ranked-draft"]
            report = Mock()

            self.assertEqual([row["label"] for row in queue(project, picks)], ["Speaker exchange", "Clip 2"])
            submit_drafts(project, picks, buffer, report)
            self.assertEqual([call.args[0] for call in report.call_args_list], [
                "Preparing Speaker exchange · YouTube Shorts", "Preparing Clip 2 · YouTube Shorts",
            ])
