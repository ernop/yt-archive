from __future__ import annotations

import io
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from yt_archive import budget, db
from yt_archive.backfill import (
    BackfillManager,
    DOWNLOAD_BUDGET_RESERVE,
    LIKED_VIDEOS_URL,
    import_video_ids,
    ingest_liked_listing,
    refresh_liked_live,
    sync_liked_from_kept,
)
from yt_archive.cli import main as cli_main
from yt_archive.creators import listing_id
from yt_archive.download import permanent_unavailable_reason
from yt_archive.settings import load_settings
from yt_archive.web import make_handler

from test_queue import fake_queue, make_video


def _disk(free_gb: float):
    free = int(free_gb * 1_000_000_000)
    return SimpleNamespace(total=1_000_000_000_000, used=1_000_000_000_000 - free, free=free)


class PermanentGoneTests(unittest.TestCase):
    def test_classifies_permanent_unavailable_errors(self):
        cases = [
            ("[youtube] abcdefghijk: Video unavailable", "video unavailable"),
            ("Video unavailable. This video is no longer available because the YouTube account associated with this video has been terminated.", "channel terminated"),
            ("This video has been removed by the uploader", "removed"),
            ("Private video. Sign in if you've been granted access to this video", "private video"),
            ("Join this channel to get access to members-only content like this video", "members-only"),
            ("This video is only available to Music Premium members", "paid or Music Premium only"),
            ("The uploader has not made this video available in your country", "region-blocked"),
            ("This video contains content from Studio, who has blocked it on copyright grounds", "copyright blocked"),
            ("This live stream recording is not available.", "live recording unavailable"),
        ]
        for msg, expected in cases:
            with self.subTest(msg=msg):
                self.assertEqual(permanent_unavailable_reason(msg), expected)

    def test_never_classifies_transient_auth_or_challenge_errors_as_gone(self):
        transient = [
            "Sign in to confirm you're not a bot",
            "Sign in to confirm your age",
            "Could not copy Firefox cookies database",
            "HTTP Error 429: Too Many Requests",
            "HTTP Error 403: Forbidden",
            "HTTP Error 503: Service Unavailable",
            "Unable to download API page: Failed to resolve 'www.youtube.com'",
            "YouTube JS challenge solving failed: n challenge solving failed",
            "Signature solving failed",
            "Requested format is not available",
            "No video formats found!",
            "stream has not started (This live event will begin in 2 hours.)",
            "Some unexpected error",
        ]
        for msg in transient:
            with self.subTest(msg=msg):
                self.assertEqual(permanent_unavailable_reason(msg), "")


class PriorityAndGoneJobTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.data = Path(self.tmp.name)
        self.queue = fake_queue(self.data)

    def test_normal_jobs_jump_ahead_of_backfill_and_promote_queued_backfill(self):
        bf1 = self.queue.submit("bfvid000001", via="liked", priority=db.PRIORITY_BACKFILL, title="Backfill 1")
        bf2 = self.queue.submit("bfvid000002", via="liked", priority=db.PRIORITY_BACKFILL, title="Backfill 2")
        live = self.queue.submit("livevid0001", via="played", priority=db.PRIORITY_NORMAL)

        # Requesting bf2 interactively promotes it ahead of bf1.
        promoted = self.queue.submit("bfvid000002", via="pasted", priority=db.PRIORITY_NORMAL)
        self.assertTrue(promoted["existing"])
        self.assertEqual(promoted["job_id"], bf2["job_id"])
        self.assertEqual(promoted["priority"], db.PRIORITY_NORMAL)

        order = [db.claim_next_job(self.data)["video_id"] for _ in range(3)]
        self.assertEqual(order, ["bfvid000002", "livevid0001", "bfvid000001"])
        self.assertEqual(bf1["priority"], db.PRIORITY_BACKFILL)

    def test_backfill_permanent_gone_marks_unavailable_without_flooding_failed_queue(self):
        job = self.queue.submit("gonevid0001", via="liked", priority=db.PRIORITY_BACKFILL, title="Deleted Clip")
        claimed = db.claim_next_job(self.data)
        with patch("yt_archive.jobs.start_download", side_effect=RuntimeError("[youtube] gonevid0001: Video unavailable")):
            self.queue._run_locked(claimed)

        finished = db.get_job(self.data, job["job_id"])
        self.assertEqual(finished["status"], "gone")
        self.assertIn("unavailable", finished["message"])
        self.assertEqual(db.queue_overview(self.data)["failed"], [])
        self.assertTrue(db.is_unavailable(self.data, "gonevid0001"))

    def test_backfill_transient_error_stays_failed_and_not_marked_unavailable(self):
        job = self.queue.submit("tempvid0001", via="liked", priority=db.PRIORITY_BACKFILL, title="Rate Limited")
        claimed = db.claim_next_job(self.data)
        with patch("yt_archive.jobs.start_download", side_effect=RuntimeError("Sign in to confirm you're not a bot")):
            self.queue._run_locked(claimed)

        finished = db.get_job(self.data, job["job_id"])
        self.assertEqual(finished["status"], "error")
        self.assertEqual([j["video_id"] for j in db.queue_overview(self.data)["failed"]], ["tempvid0001"])
        self.assertFalse(db.is_unavailable(self.data, "tempvid0001"))

    def test_interactive_gone_stays_visible_in_failed_and_manual_success_clears_unavailable(self):
        job = self.queue.submit("usergon0001", via="pasted", priority=db.PRIORITY_NORMAL)
        claimed = db.claim_next_job(self.data)
        with patch("yt_archive.jobs.start_download", side_effect=RuntimeError("Private video")):
            self.queue._run_locked(claimed)

        self.assertEqual(db.get_job(self.data, job["job_id"])["status"], "error")
        self.assertEqual([j["video_id"] for j in db.queue_overview(self.data)["failed"]], ["usergon0001"])
        self.assertTrue(db.is_unavailable(self.data, "usergon0001"))

        # Later successful download clears unavailable_videos.
        def fake_start(video_id, data_dir, **kwargs):
            folder = make_video(data_dir, video_id, shots=0, mp3=False)
            return folder / f"{video_id}.mp4"

        def fake_dump(video, data_dir, video_id, log=print):
            (data_dir / video_id / "_condensed" / "soundtrack.mp3").write_bytes(b"mp3")
            return True

        retry = self.queue.submit("usergon0001", via="pasted")
        claimed2 = db.claim_next_job(self.data)
        with patch("yt_archive.jobs.start_download", side_effect=fake_start), \
                patch("yt_archive.jobs.dump_soundtrack", side_effect=fake_dump):
            self.queue._run_locked(claimed2)
        self.assertEqual(db.get_job(self.data, retry["job_id"])["status"], "done")
        self.assertFalse(db.is_unavailable(self.data, "usergon0001"))


class BackfillOrderingAndSyncTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.data = Path(self.tmp.name)

    def test_oldest_first_preserved_across_new_likes_and_deeper_tail_and_unavailable_marking(self):
        first_listing = {
            "channel_id": "UCchanA000000000000001",
            "channel": "Channel A",
            "fetched_at": "2026-11-28T00:00:00+00:00",
            "warning": "",
            "items": [
                {"video_id": "vidnewest01", "title": "Newest", "unavailable": ""},
                {"video_id": "vidmiddle01", "title": "Middle", "unavailable": ""},
                {"video_id": "vidgone0001", "title": "[Private video]", "unavailable": "Unavailable"},
                {"video_id": "vidlive0001", "title": "Live Stream", "unavailable": "Live now"},
                {"video_id": "vidoldest01", "title": "Oldest", "unavailable": ""},
            ],
        }
        res1 = ingest_liked_listing(self.data, first_listing)
        self.assertEqual(res1["source_id"], "liked:UCchanA000000000000001")
        self.assertEqual(res1["added"], 5)
        self.assertEqual(res1["unavailable_marked"], 1)
        self.assertTrue(db.is_unavailable(self.data, "vidgone0001"))
        self.assertFalse(db.is_unavailable(self.data, "vidlive0001"))

        # Next candidate is oldest first.
        self.assertEqual(db.next_backfill_candidate(self.data)["video_id"], "vidoldest01")

        # Refresh adds 2 newer likes at the top and 1 older like at the bottom.
        second_listing = {
            "channel_id": "UCchanA000000000000001",
            "channel": "Channel A",
            "fetched_at": "2026-11-29T00:00:00+00:00",
            "warning": "",
            "items": [
                {"video_id": "vidbrand002", "title": "Brand New 2", "unavailable": ""},
                {"video_id": "vidbrand001", "title": "Brand New 1", "unavailable": ""},
                {"video_id": "vidnewest01", "title": "Newest", "unavailable": ""},
                {"video_id": "vidmiddle01", "title": "Middle", "unavailable": ""},
                {"video_id": "vidoldest01", "title": "Oldest", "unavailable": ""},
                {"video_id": "vidolder000", "title": "Even Older", "unavailable": ""},
            ],
        }
        res2 = ingest_liked_listing(self.data, second_listing)
        self.assertEqual(res2["added"], 3)
        self.assertEqual(res2["total"], 8)

        conn = db.connect(self.data)
        try:
            rows = conn.execute(
                "SELECT video_id, sort_order FROM backfill_items WHERE source_id=? ORDER BY sort_order ASC",
                ("liked:UCchanA000000000000001",),
            ).fetchall()
        finally:
            conn.close()
        ordered_ids = [r["video_id"] for r in rows]
        self.assertEqual(
            ordered_ids,
            [
                "vidolder000",
                "vidoldest01",
                "vidlive0001",
                "vidgone0001",
                "vidmiddle01",
                "vidnewest01",
                "vidbrand001",
                "vidbrand002",
            ],
        )

    def test_multi_channel_priority_and_channel_mismatch_protection(self):
        ingest_liked_listing(
            self.data,
            {
                "channel_id": "UCchanA000000000000001",
                "channel": "Channel A",
                "items": [{"video_id": "chAvid00001", "title": "A1"}],
            },
            priority=1,
            auto_refresh=True,
        )
        ingest_liked_listing(
            self.data,
            {
                "channel_id": "UCchanB000000000000002",
                "channel": "Channel B",
                "items": [{"video_id": "chBvid00001", "title": "B1"}],
            },
            priority=2,
            auto_refresh=False,
        )

        # Channel A (priority 1) comes before Channel B (priority 2).
        self.assertEqual(db.next_backfill_candidate(self.data)["video_id"], "chAvid00001")

        # Mark A1 archived -> Channel B becomes next.
        make_video(self.data, "chAvid00001", shots=0, mp3=True)
        db.rebuild(self.data)
        self.assertEqual(db.next_backfill_candidate(self.data)["video_id"], "chBvid00001")

        # Live refresh expecting Channel A while Firefox is switched to Channel B:
        # must NOT overwrite Channel A, must record mismatch error on Channel A, and update Channel B.
        def fake_fetch(url, kind, data_dir, account=False):
            return {
                "title": "Liked videos",
                "channel": "Channel B",
                "channel_id": "UCchanB000000000000002",
                "items": [
                    {"video_id": "chBvid00002", "title": "B2", "unavailable": ""},
                    {"video_id": "chBvid00001", "title": "B1", "unavailable": ""},
                ],
                "warning": "",
                "requests": 1,
            }

        res = refresh_liked_live(
            self.data,
            expected_source_id="liked:UCchanA000000000000001",
            fetcher=fake_fetch,
        )
        self.assertTrue(res["channel_mismatch"])
        src_a = db.get_backfill_source(self.data, "liked:UCchanA000000000000001")
        self.assertIn("Channel B", src_a["last_error"])
        stats = {s["id"]: s for s in db.backfill_source_stats(self.data)}
        self.assertEqual(stats["liked:UCchanA000000000000001"]["total"], 1)
        self.assertEqual(stats["liked:UCchanB000000000000002"]["total"], 2)


class BackfillManagerGuardsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.data = Path(self.tmp.name)
        self.queue = fake_queue(self.data)
        ingest_liked_listing(
            self.data,
            {
                "channel_id": "UCchanA000000000000001",
                "channel": "Channel A",
                "fetched_at": datetime.now(timezone.utc).isoformat(),
                "items": [
                    {"video_id": "likevid0003", "title": "Newest"},
                    {"video_id": "likevid0002", "title": "Second"},
                    {"video_id": "likevid0001", "title": "Oldest"},
                ],
            },
        )

    def _manager(self, *, free_gb=500.0, config=None, fetcher=None):
        cfg = {
            "enabled": True,
            "min_free_gb": 100,
            "max_per_hour": 30,
            "idle_seconds": 30,
            "refresh_hours": 24,
            "poll_seconds": 60,
            **(config or {}),
        }
        return BackfillManager(
            self.data,
            self.queue,
            cfg,
            fetcher=fetcher or Mock(),
            disk_usage_fn=lambda _: _disk(free_gb),
        )

    def test_pauses_below_disk_floor(self):
        mgr = self._manager(free_gb=50.0)
        res = mgr.step(allow_refresh=False)
        self.assertEqual(res["action"], "paused_disk")
        self.assertEqual(db.list_jobs(self.data), [])

    def test_waits_when_queue_is_busy_or_in_idle_window(self):
        mgr = self._manager()
        job = self.queue.submit("played00001", via="played")
        self.assertEqual(mgr.step(allow_refresh=False)["action"], "waiting_queue")

        db.finish_job(self.data, job["job_id"], message="downloaded · MP3 audio")
        now = datetime.now(timezone.utc).timestamp()
        # Just finished -> waiting_idle for 30s quiet window.
        self.assertEqual(mgr.step(now=now + 5, allow_refresh=False)["action"], "waiting_idle")
        # After 35s -> feeds exactly 1 oldest backfill video.
        res = mgr.step(now=now + 35, allow_refresh=False)
        self.assertEqual(res["action"], "queued")
        self.assertEqual(res["video_id"], "likevid0001")
        open_jobs = db.list_jobs(self.data)
        self.assertEqual(len(open_jobs), 1)
        self.assertEqual(open_jobs[0]["priority"], db.PRIORITY_BACKFILL)

    def test_paces_smoothly_and_reserves_youtube_download_budget(self):
        mgr = self._manager(config={"max_per_hour": 30, "idle_seconds": 0})
        now = datetime.now(timezone.utc).timestamp()

        # First video feeds immediately.
        r1 = mgr.step(now=now, allow_refresh=False)
        self.assertEqual(r1["action"], "queued")
        self.assertEqual(r1["video_id"], "likevid0001")

        # Mark it done; 10 seconds later (< 120s min_gap) -> pacing!
        db.finish_job(self.data, r1["job"]["job_id"], message="downloaded · MP3 audio")
        make_video(self.data, "likevid0001", shots=0, mp3=True)
        db.rebuild(self.data)
        self.assertEqual(mgr.step(now=now + 10, allow_refresh=False)["action"], "pacing")

        # Fill download budget up to limit - DOWNLOAD_BUDGET_RESERVE -> waiting_budget!
        for _ in range(budget.LIMITS["download"] - DOWNLOAD_BUDGET_RESERVE):
            budget.take(self.data, "download", now=now + 200)
        self.assertEqual(mgr.step(now=now + 200, allow_refresh=False)["action"], "waiting_budget")

    def test_auto_refresh_runs_when_due_and_backs_off_on_failure(self):
        stale_ts = (datetime.now(timezone.utc) - timedelta(hours=30)).isoformat()
        db.update_backfill_source_sync(self.data, "liked:UCchanA000000000000001", synced_at=stale_ts)
        fetcher = Mock(side_effect=RuntimeError("YouTube temporary error"))
        mgr = self._manager(fetcher=fetcher, config={"idle_seconds": 0})

        now = datetime.now(timezone.utc).timestamp()
        r1 = mgr.step(now=now, allow_refresh=True)
        self.assertEqual(fetcher.call_count, 1)
        self.assertIn("error", r1["refreshed"])

        # Immediate second step does NOT hammer YouTube because of 1h backoff.
        mgr.step(now=now + 60, allow_refresh=True)
        self.assertEqual(fetcher.call_count, 1)


class BackfillSettingsHttpAndCliTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.data = Path(self.tmp.name)

    def test_settings_validation_for_backfill(self):
        cfg_path = self.data / "settings.json"
        cfg_path.write_text(json.dumps({"backfill": {"max_per_hour": 25, "min_free_gb": 120}}), encoding="utf-8")
        loaded = load_settings(cfg_path)
        self.assertEqual(loaded["backfill"]["max_per_hour"], 25)
        self.assertEqual(loaded["backfill"]["min_free_gb"], 120.0)
        self.assertTrue(loaded["backfill"]["enabled"])

        cfg_path.write_text(json.dumps({"backfill": {"max_per_hour": 200}}), encoding="utf-8")
        with self.assertRaises(ValueError):
            load_settings(cfg_path)

        cfg_path.write_text(json.dumps({"backfill": {"bogus": 1}}), encoding="utf-8")
        with self.assertRaises(ValueError):
            load_settings(cfg_path)

    def test_http_endpoints_and_home_bar(self):
        queue = fake_queue(self.data)
        ingest_liked_listing(
            self.data,
            {
                "channel_id": "UCchanA000000000000001",
                "channel": "Channel A",
                "items": [
                    {"video_id": "httpvid0002", "title": "Two"},
                    {"video_id": "httpvid0001", "title": "One"},
                ],
            },
        )
        mgr = BackfillManager(self.data, queue, disk_usage_fn=lambda _: _disk(500.0))
        mgr.trigger_sync = Mock(return_value={"status": "started"})
        handler_class = make_handler(self.data, queue, Mock(), mgr)

        def req(path, payload=None, method="POST"):
            handler = handler_class.__new__(handler_class)
            raw = json.dumps(payload if payload is not None else {}).encode()
            handler.path = path
            handler.headers = {"Host": "localhost:8765", "Content-Type": "application/json", "Content-Length": str(len(raw))}
            handler.rfile = io.BytesIO(raw)
            handler.wfile = io.BytesIO()
            handler.send_response = Mock()
            handler.send_header = Mock()
            handler.end_headers = Mock()
            getattr(handler, "do_" + method)()
            return handler.send_response.call_args.args[0], handler.wfile.getvalue()

        code, raw = req("/api/backfill", method="GET")
        self.assertEqual(code, 200)
        data = json.loads(raw)
        self.assertEqual(data["totals"]["remaining"], 2)

        code, raw = req("/", method="GET")
        self.assertEqual(code, 200)
        html = raw.decode()
        self.assertIn("Liked backfill", html)
        self.assertIn("Channel A", html)
        self.assertIn('id="backfill-toggle"', html)

        code, raw = req("/api/backfill/toggle", {"enabled": False})
        self.assertEqual(code, 200)
        self.assertEqual(json.loads(raw)["state"], "paused")

        code, raw = req("/api/backfill/sync", {})
        self.assertEqual((code, json.loads(raw)), (202, {"status": "started"}))
        mgr.trigger_sync.assert_called_once()

    def test_cli_sync_from_kept_and_import_csv_and_pause_resume(self):
        db.save_listing(
            self.data,
            {
                "id": listing_id(LIKED_VIDEOS_URL),
                "url": LIKED_VIDEOS_URL,
                "kind": "playlist",
                "title": "Liked videos",
                "channel": "Channel A",
                "channel_id": "UCchanA000000000000001",
                "items": [{"video_id": "keptvid0001", "title": "Kept 1", "unavailable": ""}],
                "warning": "",
                "requests": 1,
                "account": True,
                "fetched_at": "2026-11-28T00:00:00+00:00",
            },
        )
        self.assertEqual(cli_main(["--data", str(self.data), "backfill", "sync-liked"]), 0)
        self.assertIsNotNone(db.get_backfill_source(self.data, "liked:UCchanA000000000000001"))

        csv_file = self.data / "second.csv"
        csv_file.write_text("Video ID,Playlist Video Creation Timestamp\ncsvvid00001,2024-01-01T00:00:00Z\ncsvvid00002,2025-01-01T00:00:00Z\n", encoding="utf-8")
        self.assertEqual(
            cli_main([
                "--data", str(self.data), "backfill", "import", str(csv_file),
                "--source-id", "liked:UCchanB000000000000002",
                "--label", "Liked videos (Channel B)",
                "--channel-id", "UCchanB000000000000002",
                "--channel", "Channel B",
                "--priority", "2",
                "--file-oldest-first",
            ]),
            0,
        )
        stats = {s["id"]: s for s in db.backfill_source_stats(self.data)}
        self.assertEqual(stats["liked:UCchanB000000000000002"]["total"], 2)
        self.assertEqual(stats["liked:UCchanB000000000000002"]["next_video"]["video_id"], "csvvid00001")

        self.assertEqual(cli_main(["--data", str(self.data), "backfill", "pause"]), 0)
        self.assertFalse(db.get_backfill_source(self.data, "liked:UCchanA000000000000001")["enabled"])
        self.assertEqual(cli_main(["--data", str(self.data), "backfill", "resume"]), 0)
        self.assertTrue(db.get_backfill_source(self.data, "liked:UCchanA000000000000001")["enabled"])
        self.assertEqual(cli_main(["--data", str(self.data), "backfill", "status"]), 0)


if __name__ == "__main__":
    unittest.main()
