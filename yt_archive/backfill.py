"""Auto-refreshing Liked videos backfill and gentle idle-only queue feeder."""
from __future__ import annotations

import shutil
import threading
import time
import traceback
from datetime import datetime, timezone
from pathlib import Path

from . import budget, db
from .creators import fetch_listing, listing_id
from .paths import VIDEO_ID_RE
from .settings import DEFAULT_BACKFILL_SETTINGS

LIKED_VIDEOS_URL = "https://www.youtube.com/playlist?list=LL"
SOURCE_KIND_LIKED = "youtube_liked"
SOURCE_KIND_LIST = "video_list"
# Always keep headroom in the hourly YouTube budgets for interactive watches/pastes/browsing.
DOWNLOAD_BUDGET_RESERVE = 20
LISTING_BUDGET_RESERVE = 100
REFRESH_FAILURE_BACKOFF_SECONDS = 3600.0


def liked_source_id(channel_id: str) -> str:
    cleaned = (channel_id or "").strip()
    return f"liked:{cleaned}" if cleaned else "liked:default"


def _parse_iso(stamp: str) -> float | None:
    if not stamp:
        return None
    try:
        dt = datetime.fromisoformat(stamp)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    except ValueError:
        return None


def _iso_from_ts(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).isoformat()


def ingest_liked_listing(
    data_dir: Path,
    listing: dict,
    *,
    priority: int | None = None,
    auto_refresh: bool | None = None,
    enabled: bool | None = None,
) -> dict:
    """Merge a completed list=LL listing into its channel-keyed backfill source (oldest first)."""
    items = listing.get("items") or []
    channel_id = str(listing.get("channel_id") or "").strip()
    channel = str(listing.get("channel") or "").strip()
    source_id = liked_source_id(channel_id)

    existing = db.get_backfill_source(data_dir, source_id)
    all_sources = db.list_backfill_sources(data_dir)
    if priority is None:
        if existing:
            priority = existing["priority"]
        else:
            liked_priorities = [s["priority"] for s in all_sources if s["kind"] == SOURCE_KIND_LIKED]
            priority = (max(liked_priorities) + 1) if liked_priorities else 1
    if auto_refresh is None:
        auto_refresh = existing["auto_refresh"] if existing else (priority == 1)
    if enabled is None:
        enabled = existing["enabled"] if existing else True

    label = f"Liked videos ({channel})" if channel else "Liked videos"
    db.upsert_backfill_source(
        data_dir,
        source_id=source_id,
        kind=SOURCE_KIND_LIKED,
        url=LIKED_VIDEOS_URL,
        channel_id=channel_id,
        channel=channel,
        label=label,
        priority=priority,
        order_mode="oldest_first",
        auto_refresh=auto_refresh,
        enabled=enabled,
    )
    merged = db.merge_backfill_items(data_dir, source_id, items, newest_first=True)
    synced_at = str(listing.get("fetched_at") or _iso_from_ts(time.time()))
    warning = str(listing.get("warning") or "")
    db.update_backfill_source_sync(data_dir, source_id, synced_at=synced_at, error=warning)
    return {
        "source_id": source_id,
        "channel_id": channel_id,
        "channel": channel,
        "label": label,
        "priority": priority,
        "auto_refresh": auto_refresh,
        "warning": warning,
        **merged,
    }


def sync_liked_from_kept(
    data_dir: Path,
    *,
    priority: int | None = None,
    auto_refresh: bool | None = None,
) -> dict:
    """Seed or update a liked backfill source from yt-archive's already-kept list=LL cache."""
    kept = db.get_listing(data_dir, listing_id(LIKED_VIDEOS_URL))
    if not kept:
        raise ValueError(
            "No kept Liked videos (list=LL) listing yet. Run with --refresh or click Refresh liked."
        )
    return ingest_liked_listing(
        data_dir, kept, priority=priority, auto_refresh=auto_refresh
    )


def refresh_liked_live(
    data_dir: Path,
    *,
    expected_source_id: str | None = None,
    priority: int | None = None,
    auto_refresh: bool | None = None,
    fetcher=fetch_listing,
) -> dict:
    """Fetch list=LL with Firefox cookies, cache it in youtube_listings, and merge into backfill.

    Checks the returned channel_id so switching channels in Firefox never overwrites another
    channel's backfill list; instead it ingests into the channel YouTube actually returned.
    """
    if not budget.take(data_dir, "listing"):
        raise budget.exceeded(data_dir, "listing")
    result = fetcher(LIKED_VIDEOS_URL, "playlist", data_dir, account=True)
    fetched_at = _iso_from_ts(time.time())
    listing = {
        **result,
        "id": listing_id(LIKED_VIDEOS_URL),
        "url": LIKED_VIDEOS_URL,
        "kind": "playlist",
        "account": True,
        "fetched_at": fetched_at,
    }
    db.save_listing(data_dir, listing)

    returned_channel_id = str(listing.get("channel_id") or "").strip()
    returned_channel = str(listing.get("channel") or "").strip()
    actual_source_id = liked_source_id(returned_channel_id)

    if expected_source_id and expected_source_id != actual_source_id:
        who = returned_channel or returned_channel_id or "another YouTube account"
        db.update_backfill_source_sync(
            data_dir,
            expected_source_id,
            error=f"Firefox was signed into {who}; skipped refreshing this channel.",
        )
        # If the returned channel already has its own backfill source, keep it fresh too.
        if db.get_backfill_source(data_dir, actual_source_id):
            ingested = ingest_liked_listing(data_dir, listing)
            return {**ingested, "channel_mismatch": True, "expected_source_id": expected_source_id}
        return {
            "source_id": expected_source_id,
            "actual_source_id": actual_source_id,
            "channel_id": returned_channel_id,
            "channel": returned_channel,
            "channel_mismatch": True,
            "added": 0,
            "total": 0,
            "unavailable_marked": 0,
        }

    return ingest_liked_listing(
        data_dir, listing, priority=priority, auto_refresh=auto_refresh
    )


def import_video_ids(
    data_dir: Path,
    *,
    source_id: str,
    label: str,
    items: list[dict],
    channel_id: str = "",
    channel: str = "",
    priority: int = 2,
    order_mode: str = "oldest_first",
    auto_refresh: bool = False,
    newest_first: bool = True,
    kind: str = SOURCE_KIND_LIKED,
    url: str = LIKED_VIDEOS_URL,
) -> dict:
    """Import an explicit list of YouTube video dicts ({video_id, title?, channel?, duration?})."""
    cleaned = []
    for row in items:
        vid = str(row.get("video_id") or "").strip()
        if not VIDEO_ID_RE.fullmatch(vid):
            continue
        cleaned.append(
            {
                "video_id": vid,
                "title": str(row.get("title") or ""),
                "channel": str(row.get("channel") or ""),
                "duration": row.get("duration"),
                "unavailable": str(row.get("unavailable") or ""),
            }
        )
    db.upsert_backfill_source(
        data_dir,
        source_id=source_id,
        kind=kind,
        url=url,
        channel_id=channel_id,
        channel=channel,
        label=label,
        priority=priority,
        order_mode=order_mode,
        auto_refresh=auto_refresh,
        enabled=True,
    )
    merged = db.merge_backfill_items(data_dir, source_id, cleaned, newest_first=newest_first)
    db.update_backfill_source_sync(data_dir, source_id, synced_at=_iso_from_ts(time.time()), error="")
    return {"source_id": source_id, "label": label, "priority": priority, **merged}


class BackfillManager:
    """Background manager that periodically refreshes Liked videos and feeds 1 job when idle."""

    def __init__(
        self,
        data_dir: Path,
        queue,
        config: dict | None = None,
        *,
        fetcher=fetch_listing,
        disk_usage_fn=shutil.disk_usage,
    ):
        self.data_dir = Path(data_dir)
        self.queue = queue
        self.config = {**DEFAULT_BACKFILL_SETTINGS, **(config or {})}
        self._fetcher = fetcher
        self._disk_usage = disk_usage_fn
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._sync_lock = threading.Lock()
        self._syncing = False
        self._last_sync_error = ""
        self._refresh_backoff_until: dict[str, float] = {}
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        if hasattr(self.queue, "set_on_job_done"):
            self.queue.set_on_job_done(self.wake)
        self._thread = threading.Thread(
            target=self._loop, name="ytarchive-backfill", daemon=True
        )
        self._thread.start()

    def close(self, timeout: float = 5.0) -> None:
        self._stop.set()
        self._wake.set()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=timeout)

    def wake(self, *_args) -> None:
        self._wake.set()

    def trigger_sync(self) -> dict:
        """Start a live list=LL refresh in the background so HTTP callers don't block."""
        with self._sync_lock:
            if self._syncing:
                return {"status": "syncing"}
            self._syncing = True
            self._last_sync_error = ""

        def run() -> None:
            try:
                result = refresh_liked_live(self.data_dir, fetcher=self._fetcher)
                print(
                    f"[backfill] synced {result.get('source_id')}: "
                    f"+{result.get('added', 0)} new, {result.get('total', 0)} total",
                    flush=True,
                )
            except Exception as exc:
                self._last_sync_error = str(exc) or type(exc).__name__
                print(f"[backfill] sync failed: {self._last_sync_error}", flush=True)
            finally:
                with self._sync_lock:
                    self._syncing = False
                self.wake()

        threading.Thread(target=run, name="ytarchive-backfill-sync", daemon=True).start()
        return {"status": "started"}

    def _free_bytes(self) -> int:
        return int(self._disk_usage(self.data_dir).free)

    def _evaluate(self, now: float) -> dict:
        """Compute current eligibility, wait reason, and next wake time without side effects."""
        cfg = self.config
        sources = db.backfill_source_stats(self.data_dir)
        enabled_sources = [s for s in sources if s["enabled"]]
        free_bytes = self._free_bytes()
        min_free_bytes = int(round(float(cfg["min_free_gb"]) * 1_000_000_000))
        disk_ok = free_bytes >= min_free_bytes
        max_per_hour = int(cfg["max_per_hour"])
        min_gap = 3600.0 / max_per_hour
        idle_seconds = float(cfg["idle_seconds"])

        since_1h = _iso_from_ts(now - budget.WINDOW)
        recent_iso = db.recent_backfill_job_times(self.data_dir, since_1h)
        recent_ts = [ts for ts in (_parse_iso(s) for s in recent_iso) if ts is not None]
        dl_used = len(db.youtube_request_times(self.data_dir, "download", now - budget.WINDOW))
        dl_limit = budget.LIMITS["download"]
        idle_info = db.queue_idle_info(self.data_dir)
        queue_idle = self.queue.is_idle() if hasattr(self.queue, "is_idle") else (idle_info["open_count"] == 0)

        totals = {
            key: sum(int(s[key]) for s in sources)
            for key in ("total", "saved", "remaining", "unavailable", "queued", "failed")
        }

        state = "ready"
        detail = "Ready to feed next video"
        next_at: float | None = None

        if not sources:
            state = "no_sources"
            detail = "No backfill lists configured"
        elif not cfg["enabled"]:
            state = "paused_config"
            detail = "Backfill disabled in settings.json"
        elif not enabled_sources:
            state = "paused"
            detail = "Backfill paused"
        elif totals["remaining"] == 0 and totals["queued"] == 0:
            state = "caught_up"
            detail = "All listed videos are archived or unavailable"
        elif not disk_ok:
            state = "paused_disk"
            detail = (
                f"Paused: {free_bytes / 1e9:.1f} GB free is below the "
                f"{cfg['min_free_gb']:g} GB safety floor"
            )
        elif not queue_idle:
            state = "waiting_queue"
            detail = "Waiting for the download queue to finish"
        else:
            last_act = _parse_iso(idle_info["last_activity_at"])
            if last_act is not None and (now - last_act) < idle_seconds:
                next_at = last_act + idle_seconds
                state = "waiting_idle"
                detail = f"Waiting {int(max(1, round(next_at - now)))}s for queue quiet window"
            elif len(recent_ts) >= max_per_hour:
                next_at = recent_ts[len(recent_ts) - max_per_hour] + budget.WINDOW
                state = "pacing"
                detail = f"Paced at {max_per_hour}/hr · next at {budget.clock(next_at)}"
            elif recent_ts and (now - recent_ts[-1]) < min_gap:
                next_at = recent_ts[-1] + min_gap
                state = "pacing"
                detail = f"Next backfill video at {budget.clock(next_at)}"
            elif dl_used >= dl_limit - DOWNLOAD_BUDGET_RESERVE:
                next_at = budget.free_at(self.data_dir, "download", now)
                state = "waiting_budget"
                detail = f"Reserving YouTube download budget for live watches ({dl_used}/{dl_limit} used)"

        return {
            "enabled": bool(cfg["enabled"]),
            "active_sources": len(enabled_sources),
            "syncing": self._syncing,
            "last_sync_error": self._last_sync_error,
            "state": state,
            "detail": detail,
            "next_at": _iso_from_ts(next_at) if next_at is not None else "",
            "next_at_ts": next_at,
            "disk_free_bytes": free_bytes,
            "min_free_bytes": min_free_bytes,
            "disk_ok": disk_ok,
            "backfill_last_hour": len(recent_ts),
            "max_per_hour": max_per_hour,
            "download_budget_used": dl_used,
            "download_budget_limit": dl_limit,
            "unavailable_total": db.count_unavailable(self.data_dir),
            "totals": totals,
            "sources": sources,
            "config": dict(cfg),
        }

    def status(self, now: float | None = None) -> dict:
        data = self._evaluate(time.time() if now is None else now)
        data.pop("next_at_ts", None)
        return data

    def _maybe_refresh_due_sources(self, now: float) -> dict | None:
        cfg = self.config
        if not cfg["enabled"]:
            return None
        refresh_sec = float(cfg["refresh_hours"]) * 3600.0
        sources = db.list_backfill_sources(self.data_dir)
        due = []
        for s in sources:
            if not s["enabled"] or not s["auto_refresh"] or s["kind"] != SOURCE_KIND_LIKED:
                continue
            if now < self._refresh_backoff_until.get(s["id"], 0.0):
                continue
            last_ts = _parse_iso(s["last_synced_at"])
            if last_ts is None or (now - last_ts) >= refresh_sec:
                due.append(s)
        if not due:
            return None
        listing_used = len(db.youtube_request_times(self.data_dir, "listing", now - budget.WINDOW))
        if listing_used > budget.LIMITS["listing"] - LISTING_BUDGET_RESERVE:
            return None
        with self._sync_lock:
            if self._syncing:
                return None
            self._syncing = True
        target = due[0]
        try:
            result = refresh_liked_live(
                self.data_dir, expected_source_id=target["id"], fetcher=self._fetcher
            )
            if result.get("channel_mismatch"):
                self._refresh_backoff_until[target["id"]] = now + REFRESH_FAILURE_BACKOFF_SECONDS
            else:
                self._refresh_backoff_until.pop(target["id"], None)
            print(
                f"[backfill] auto-refreshed {target['id']}: "
                f"+{result.get('added', 0)} new, {result.get('total', 0)} total",
                flush=True,
            )
            return result
        except Exception as exc:
            err = str(exc) or type(exc).__name__
            self._last_sync_error = err
            self._refresh_backoff_until[target["id"]] = now + REFRESH_FAILURE_BACKOFF_SECONDS
            db.update_backfill_source_sync(self.data_dir, target["id"], error=err)
            print(f"[backfill] auto-refresh of {target['id']} failed: {err}", flush=True)
            return {"error": err, "source_id": target["id"]}
        finally:
            with self._sync_lock:
                self._syncing = False

    def step(self, now: float | None = None, *, allow_refresh: bool = True) -> dict:
        """Run one backfill decision cycle: refresh if due, else feed at most 1 video if ready."""
        ts = time.time() if now is None else now
        refreshed = self._maybe_refresh_due_sources(ts) if allow_refresh else None
        ev = self._evaluate(ts)
        if ev["state"] != "ready":
            return {"action": ev["state"], "detail": ev["detail"], "refreshed": refreshed}
        candidate = db.next_backfill_candidate(self.data_dir)
        if not candidate:
            return {"action": "caught_up", "detail": "No remaining backfill items", "refreshed": refreshed}
        via = "liked" if candidate["source_kind"] == SOURCE_KIND_LIKED else "backfill"
        job = self.queue.submit(
            candidate["video_id"],
            via=via,
            priority=db.PRIORITY_BACKFILL,
            title=candidate["title"],
        )
        print(
            f"[backfill] queued {candidate['video_id']} ({candidate['source_label']}): "
            f"{candidate['title'][:80]}",
            flush=True,
        )
        return {
            "action": "queued",
            "video_id": candidate["video_id"],
            "source_id": candidate["source_id"],
            "job": job,
            "refreshed": refreshed,
        }

    def _loop(self) -> None:
        poll = float(self.config["poll_seconds"])
        while not self._stop.is_set():
            try:
                self.step()
            except Exception:
                traceback.print_exc()
            wait_for = poll
            try:
                ev = self._evaluate(time.time())
                if ev["next_at_ts"] is not None:
                    delta = max(1.0, ev["next_at_ts"] - time.time() + 0.5)
                    wait_for = min(poll, delta)
            except Exception:
                pass
            self._wake.wait(timeout=wait_for)
            self._wake.clear()
