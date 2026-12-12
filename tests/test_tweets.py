from __future__ import annotations

import io
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from yt_archive import db
from yt_archive.download import _yt_dlp_failure, download, write_archive_json
from yt_archive.jobs import JobQueue
from yt_archive.paths import (
    is_tweet,
    list_archived_ids,
    load_archive_info,
    parse_video_id,
    site_name,
    watch_url,
)
from yt_archive.web import make_handler

TWEET = "x-1234567890123456789"
LOGIN_REQUIRED = (
    "ERROR: [twitter] 1234567890123456789: NSFW tweet requires authentication. Use --cookies, "
    "--cookies-from-browser, --username and --password, --netrc-cmd, or --netrc (twitter) "
    "to provide account credentials."
)
NO_VIDEO = "ERROR: [twitter] 1234567890123456789: No video could be found in this tweet"
STOPPED = "ERROR: [twitter] stopped by the test"
DRM = "ERROR: [youtube] choose00001: This video is DRM protected"


class TweetIdTests(unittest.TestCase):
    def test_tweet_links_become_x_archive_ids(self):
        for link in (
            "https://x.com/someone/status/1234567890123456789",
            "https://twitter.com/someone/status/1234567890123456789?s=20&t=abc",
            "https://mobile.twitter.com/someone/status/1234567890123456789/video/1",
            "x.com/i/status/1234567890123456789",
            "https://x.com/i/web/status/1234567890123456789",
            TWEET,
        ):
            with self.subTest(link=link):
                self.assertEqual(parse_video_id(link), TWEET)

    def test_youtube_ids_are_unchanged_and_other_links_refused(self):
        self.assertEqual(parse_video_id("https://youtu.be/choose00001"), "choose00001")
        for youtube_id in ("x-123456789", "x-Ab3_dEf9Q"):
            with self.subTest(youtube_id=youtube_id):
                self.assertEqual(parse_video_id(youtube_id), youtube_id)
                self.assertFalse(is_tweet(youtube_id))
                self.assertEqual(site_name(youtube_id), "YouTube")
        for bad in (
            "https://x.com/someone",
            "https://fixupx.com/a/status/1234567890123456789",
            "https://x.com/a/status/12345678901234567890",
            "x-12",
        ):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                parse_video_id(bad)

    def test_site_and_link(self):
        self.assertEqual(site_name(TWEET), "X")
        self.assertEqual(watch_url(TWEET), "https://x.com/i/status/1234567890123456789")
        self.assertEqual(site_name("choose00001"), "YouTube")
        self.assertEqual(watch_url("choose00001"), "https://www.youtube.com/watch?v=choose00001")

    def test_tweet_folders_are_listed_with_youtube_ones(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp)
            for name in (TWEET, "choose00001", "x-12", "_condensed"):
                (data / name).mkdir()
            self.assertEqual(list_archived_ids(data), ["choose00001", TWEET])


class TweetDownloadTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.data = Path(tmp.name)

    def run_yt_dlp(self, video_id, *outputs):
        """Each command download() hands yt-dlp, the budgets it paid from, and its error.

        Every yt-dlp run prints the next of outputs and fails.
        """
        procs = []
        for line in outputs or (STOPPED,):
            proc = Mock(stdout=iter([line]))
            proc.wait.return_value = 1
            procs.append(proc)
        with (
            patch("yt_archive.download.budget.wait_and_take") as wait,
            patch("yt_archive.download.yt_dlp_bin", return_value="yt-dlp"),
            patch("yt_archive.download.subprocess.Popen", side_effect=procs) as popen,
            self.assertRaises(RuntimeError) as failed,
        ):
            download(video_id, self.data, log=lambda *_: None)
        return (
            [call.args[0] for call in popen.call_args_list],
            [call.args[1] for call in wait.call_args_list],
            str(failed.exception),
        )

    def test_tweets_are_read_without_an_account_and_only_by_x_extractors(self):
        (cmd,), kinds, _ = self.run_yt_dlp(TWEET)
        self.assertEqual(kinds, ["x-download"])
        self.assertFalse([arg for arg in cmd if arg.startswith("--cookies")])
        self.assertEqual(cmd[cmd.index("--use-extractors") + 1], "twitter.*")
        self.assertEqual(cmd[cmd.index("--playlist-items") + 1], "1")
        self.assertEqual(cmd[-1], "https://x.com/i/status/1234567890123456789")

    def test_a_tweet_x_hides_from_readers_without_an_account_is_asked_again_with_the_x_login(self):
        for tweet, refusal in (("x-1234567890123456780", NO_VIDEO), ("x-1234567890123456781", LOGIN_REQUIRED)):
            with self.subTest(refusal=refusal):
                (guest, signed_in), kinds, error = self.run_yt_dlp(tweet, refusal, STOPPED)
                self.assertEqual(kinds, ["x-download", "x-account"])
                self.assertFalse([arg for arg in guest if arg.startswith("--cookies")])
                self.assertEqual(signed_in[signed_in.index("--cookies-from-browser") + 1], "firefox")
                self.assertEqual(signed_in[signed_in.index("--use-extractors") + 1], "twitter.*")
                self.assertEqual(signed_in[-1], guest[-1])
                self.assertEqual(error, "[twitter] stopped by the test")
                self.assertTrue(db.x_hidden(self.data, tweet))

    def test_a_tweet_known_to_be_hidden_goes_straight_to_the_x_login(self):
        db.mark_x_hidden(self.data, [TWEET])
        (cmd,), kinds, _ = self.run_yt_dlp(TWEET, NO_VIDEO)
        self.assertEqual(kinds, ["x-account"])
        self.assertEqual(cmd[cmd.index("--cookies-from-browser") + 1], "firefox")
        self.assertEqual(cmd[cmd.index("--use-extractors") + 1], "twitter.*")
        self.assertEqual(cmd[-1], "https://x.com/i/status/1234567890123456789")

    def test_other_failures_do_not_mark_a_tweet_hidden(self):
        self.run_yt_dlp(TWEET, STOPPED)
        self.assertFalse(db.x_hidden(self.data, TWEET))

    def test_youtube_downloads_keep_their_recipe(self):
        (cmd,), kinds, _ = self.run_yt_dlp("choose00001", NO_VIDEO)
        self.assertEqual(kinds, ["download"])
        self.assertEqual(cmd[cmd.index("--cookies-from-browser") + 1], "firefox")
        self.assertNotIn("--use-extractors", cmd)
        self.assertEqual(cmd[-1], "https://www.youtube.com/watch?v=choose00001")

    def test_youtube_drm_failure_is_retried_without_cookies(self):
        (signed_in, guest), kinds, error = self.run_yt_dlp("choose00001", DRM, STOPPED)
        self.assertEqual(kinds, ["download", "download"])
        self.assertEqual(
            signed_in[signed_in.index("--cookies-from-browser") + 1], "firefox"
        )
        self.assertNotIn("--cookies-from-browser", guest)
        self.assertEqual(guest[-1], signed_in[-1])
        self.assertIn("DRM-protected", error)
        self.assertIn("[twitter] stopped by the test", error)

    def test_drm_warning_alone_does_not_trigger_a_retry(self):
        warning = (
            "WARNING: [youtube] Some web_creator client https formats have been skipped "
            "as they are DRM protected."
        )
        (cmd,), kinds, error = self.run_yt_dlp("choose00001", warning)
        self.assertEqual(kinds, ["download"])
        self.assertIn("--cookies-from-browser", cmd)
        self.assertEqual(error, "yt-dlp failed: " + warning)

    def test_failures_say_why_there_is_no_video(self):
        for refusal in (LOGIN_REQUIRED, NO_VIDEO):
            with self.subTest(refusal=refusal):
                self.assertIn("even with your X login from Firefox", _yt_dlp_failure([refusal], "X"))
        elsewhere = "ERROR: No suitable extractor found for URL https://youtu.be/choose00001"
        self.assertEqual(
            _yt_dlp_failure([elsewhere], "X"),
            "This tweet has no video of its own; it links to https://youtu.be/choose00001",
        )

    def test_tweet_metadata_has_no_youtube_channel(self):
        folder = self.data / TWEET
        folder.mkdir()
        video = folder / "Someone-1111111111111111111.mp4"
        video.write_bytes(b"video")
        (folder / "Someone-1111111111111111111.info.json").write_text(json.dumps({
            "id": "1111111111111111111",
            "display_id": "1234567890123456789",
            "title": "Someone - a tweet",
            "uploader": "Someone",
            "uploader_id": "someone",
            "channel_id": "2222222222222222222",
            "duration": 79.566,
            "upload_date": "20261025",
            "webpage_url": "https://x.com/someone/status/1234567890123456789",
        }), encoding="utf-8")
        write_archive_json(self.data, TWEET, video)
        info = load_archive_info(self.data, TWEET)
        self.assertEqual((info["video_id"], info["channel"], info["channel_id"]), (TWEET, "Someone", ""))
        self.assertEqual(info["url"], "https://x.com/someone/status/1234567890123456789")
        self.assertEqual([row["video_id"] for row in db.list_videos(self.data)], [TWEET])


class TweetPageTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.data = Path(tmp.name)
        queue = JobQueue.__new__(JobQueue)
        queue.data_dir = self.data
        queue._cv = threading.Condition()
        self.handler_class = make_handler(self.data, queue, Mock())

    def request(self, path, payload=None, method="POST"):
        handler = self.handler_class.__new__(self.handler_class)
        raw = json.dumps(payload or {}).encode()
        handler.path = path
        handler.headers = {"Host": "localhost:8765", "Content-Type": "application/json", "Content-Length": str(len(raw))}
        handler.rfile = io.BytesIO(raw)
        handler.wfile = io.BytesIO()
        handler.send_response = Mock()
        handler.send_header = Mock()
        handler.end_headers = Mock()
        getattr(handler, "do_" + method)()
        return handler.send_response.call_args.args[0], handler.wfile.getvalue()

    def test_a_pasted_tweet_is_queued_and_its_page_links_to_x(self):
        code, raw = self.request("/api/get", {"url": "https://x.com/someone/status/1234567890123456789"})
        self.assertEqual((code, json.loads(raw)["video_id"]), (202, TWEET))
        folder = self.data / TWEET
        folder.mkdir()
        (folder / "Someone-1111111111111111111.mp4").write_bytes(b"video")
        (folder / "archive.json").write_text(json.dumps({"video_id": TWEET, "title": "a tweet"}), encoding="utf-8")
        code, raw = self.request(f"/v/{TWEET}", method="GET")
        self.assertEqual(code, 200)
        html = raw.decode()
        self.assertIn('href="https://x.com/i/status/1234567890123456789" target="_blank" rel="noopener noreferrer">X</a>', html)
        self.assertIn(f'id="page-data">{{"vid": "{TWEET}", "site": "X"}}</script>', html)

    def test_a_percent_in_the_file_name_is_escaped_in_the_video_link(self):
        folder = self.data / TWEET
        folder.mkdir()
        (folder / "Someone_-_90%_-_...-1111111111111111111.mp4").write_bytes(b"video")
        (folder / "archive.json").write_text(json.dumps({"video_id": TWEET, "title": "a tweet"}), encoding="utf-8")
        link = f"/media/{TWEET}/Someone_-_90%25_-_...-1111111111111111111.mp4"
        code, raw = self.request(f"/v/{TWEET}", method="GET")
        self.assertEqual(code, 200)
        self.assertIn(f'<video controls preload="metadata" src="{link}?v=', raw.decode())
        self.assertEqual(self.request(link, method="GET"), (200, b"video"))


if __name__ == "__main__":
    unittest.main()
