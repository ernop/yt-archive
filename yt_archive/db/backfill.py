"""Durable backfill sources, ordered item lists, and permanently unavailable videos."""
from __future__ import annotations

import sqlite3
from pathlib import Path

from ..paths import find_video_file
from .core import _now, connect

PERMANENT_LISTING_REASONS = frozenset({"Unavailable", "Restricted"})


def mark_unavailable(
    data_dir: Path,
    video_id: str,
    *,
    reason: str,
    title: str = "",
    source: str = "",
) -> None:
    """Record a permanently unavailable video so backfill never retries it."""
    now = _now()
    conn = connect(data_dir)
    try:
        conn.execute(
            """
            INSERT INTO unavailable_videos (video_id, title, reason, source, noted_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(video_id) DO UPDATE SET
              title=CASE WHEN excluded.title != '' THEN excluded.title ELSE unavailable_videos.title END,
              reason=CASE WHEN excluded.reason != '' THEN excluded.reason ELSE unavailable_videos.reason END,
              source=CASE WHEN excluded.source != '' THEN excluded.source ELSE unavailable_videos.source END,
              noted_at=excluded.noted_at
            """,
            (video_id, str(title or "")[:500], str(reason or "")[:300], str(source or "")[:100], now),
        )
        conn.commit()
    finally:
        conn.close()


def clear_unavailable(data_dir: Path, video_id: str) -> bool:
    """Remove a video from unavailable_videos (e.g. after a manual download succeeds)."""
    conn = connect(data_dir)
    try:
        removed = conn.execute(
            "DELETE FROM unavailable_videos WHERE video_id=?", (video_id,)
        ).rowcount
        conn.commit()
        return bool(removed)
    finally:
        conn.close()


def is_unavailable(data_dir: Path, video_id: str) -> bool:
    conn = connect(data_dir)
    try:
        return (
            conn.execute(
                "SELECT 1 FROM unavailable_videos WHERE video_id=?", (video_id,)
            ).fetchone()
            is not None
        )
    finally:
        conn.close()


def count_unavailable(data_dir: Path) -> int:
    conn = connect(data_dir)
    try:
        return conn.execute("SELECT COUNT(*) FROM unavailable_videos").fetchone()[0]
    finally:
        conn.close()


def list_unavailable(data_dir: Path, limit: int = 200) -> list[dict]:
    conn = connect(data_dir)
    try:
        rows = conn.execute(
            "SELECT video_id, title, reason, source, noted_at FROM unavailable_videos "
            "ORDER BY noted_at DESC LIMIT ?",
            (max(1, int(limit)),),
        ).fetchall()
        return [dict(row) for row in rows]
    finally:
        conn.close()


def _source_public(row: sqlite3.Row | None) -> dict | None:
    if row is None:
        return None
    out = dict(row)
    out["auto_refresh"] = bool(out.get("auto_refresh"))
    out["enabled"] = bool(out.get("enabled"))
    return out


def upsert_backfill_source(
    data_dir: Path,
    *,
    source_id: str,
    kind: str,
    url: str,
    channel_id: str = "",
    channel: str = "",
    label: str = "",
    priority: int = 10,
    order_mode: str = "oldest_first",
    auto_refresh: bool = True,
    enabled: bool = True,
) -> dict:
    if order_mode not in ("oldest_first", "newest_first"):
        raise ValueError("order_mode must be oldest_first or newest_first")
    now = _now()
    conn = connect(data_dir)
    try:
        conn.execute(
            """
            INSERT INTO backfill_sources (
              id, kind, url, channel_id, channel, label, priority,
              order_mode, auto_refresh, enabled, last_synced_at, last_error, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '', '', ?)
            ON CONFLICT(id) DO UPDATE SET
              kind=excluded.kind,
              url=excluded.url,
              channel_id=CASE WHEN excluded.channel_id != '' THEN excluded.channel_id ELSE backfill_sources.channel_id END,
              channel=CASE WHEN excluded.channel != '' THEN excluded.channel ELSE backfill_sources.channel END,
              label=CASE WHEN excluded.label != '' THEN excluded.label ELSE backfill_sources.label END,
              priority=excluded.priority,
              order_mode=excluded.order_mode,
              auto_refresh=excluded.auto_refresh,
              enabled=excluded.enabled
            """,
            (
                source_id,
                kind,
                url,
                channel_id,
                channel,
                label or channel or source_id,
                int(priority),
                order_mode,
                1 if auto_refresh else 0,
                1 if enabled else 0,
                now,
            ),
        )
        conn.commit()
        row = conn.execute(
            "SELECT * FROM backfill_sources WHERE id=?", (source_id,)
        ).fetchone()
        return _source_public(row)
    finally:
        conn.close()


def get_backfill_source(data_dir: Path, source_id: str) -> dict | None:
    conn = connect(data_dir)
    try:
        row = conn.execute(
            "SELECT * FROM backfill_sources WHERE id=?", (source_id,)
        ).fetchone()
        return _source_public(row)
    finally:
        conn.close()


def list_backfill_sources(data_dir: Path) -> list[dict]:
    conn = connect(data_dir)
    try:
        rows = conn.execute(
            "SELECT * FROM backfill_sources ORDER BY priority ASC, created_at ASC"
        ).fetchall()
        return [_source_public(row) for row in rows]
    finally:
        conn.close()


def set_backfill_source_enabled(data_dir: Path, source_id: str | None, enabled: bool) -> int:
    conn = connect(data_dir)
    try:
        if source_id:
            changed = conn.execute(
                "UPDATE backfill_sources SET enabled=? WHERE id=?",
                (1 if enabled else 0, source_id),
            ).rowcount
        else:
            changed = conn.execute(
                "UPDATE backfill_sources SET enabled=?",
                (1 if enabled else 0,),
            ).rowcount
        conn.commit()
        return changed
    finally:
        conn.close()


def update_backfill_source_sync(
    data_dir: Path,
    source_id: str,
    *,
    synced_at: str | None = None,
    error: str = "",
) -> None:
    conn = connect(data_dir)
    try:
        if synced_at is not None:
            conn.execute(
                "UPDATE backfill_sources SET last_synced_at=?, last_error=? WHERE id=?",
                (synced_at, str(error or "")[:1000], source_id),
            )
        else:
            conn.execute(
                "UPDATE backfill_sources SET last_error=? WHERE id=?",
                (str(error or "")[:1000], source_id),
            )
        conn.commit()
    finally:
        conn.close()


def merge_backfill_items(
    data_dir: Path,
    source_id: str,
    items: list[dict],
    *,
    newest_first: bool = True,
) -> dict:
    """Merge a playlist's items into backfill_items while keeping strict chronological sort_order.

    `items` is in listing order (newest first by default for YouTube LL/WL). Lower sort_order
    means older, so ordering by sort_order ASC processes oldest items first across refreshes.
    """
    ordered = list(items) if newest_first else list(reversed(items))
    # Deduplicate preserving order (first occurrence wins).
    deduped: list[dict] = []
    seen_in_batch: set[str] = set()
    for row in ordered:
        vid = row.get("video_id")
        if not isinstance(vid, str) or not vid or vid in seen_in_batch:
            continue
        seen_in_batch.add(vid)
        deduped.append(row)

    now = _now()
    added = 0
    unavailable_marked = 0
    conn = connect(data_dir)
    try:
        conn.execute("BEGIN IMMEDIATE")
        existing = {
            row["video_id"]: row["sort_order"]
            for row in conn.execute(
                "SELECT video_id, sort_order FROM backfill_items WHERE source_id=?",
                (source_id,),
            )
        }
        to_insert: list[tuple] = []
        to_update: list[tuple] = []

        if not existing:
            # First sync: oldest item at end of deduped gets sort_order=1, newest gets len(deduped).
            for rank, row in enumerate(reversed(deduped), start=1):
                to_insert.append(
                    (
                        source_id,
                        row["video_id"],
                        str(row.get("title") or "")[:500],
                        str(row.get("channel") or "")[:200],
                        row.get("duration"),
                        rank,
                        now,
                    )
                )
        else:
            min_order = min(existing.values())
            max_order = max(existing.values())
            known_indices = [
                idx for idx, row in enumerate(deduped) if row["video_id"] in existing
            ]
            first_known = known_indices[0] if known_indices else len(deduped)
            last_known = known_indices[-1] if known_indices else -1

            # 1. Newer items (indices 0 .. first_known - 1): assign above max_order, oldest-new first.
            next_high = max_order
            for idx in range(first_known - 1, -1, -1):
                row = deduped[idx]
                next_high += 1
                to_insert.append(
                    (
                        source_id,
                        row["video_id"],
                        str(row.get("title") or "")[:500],
                        str(row.get("channel") or "")[:200],
                        row.get("duration"),
                        next_high,
                        now,
                    )
                )

            # 2. Older items discovered past the old tail (indices last_known + 1 .. end):
            #    assign below min_order so the oldest gets the lowest sort_order.
            next_low = min_order
            if known_indices:
                for idx in range(last_known + 1, len(deduped)):
                    row = deduped[idx]
                    next_low -= 1
                    to_insert.append(
                        (
                            source_id,
                            row["video_id"],
                            str(row.get("title") or "")[:500],
                            str(row.get("channel") or "")[:200],
                            row.get("duration"),
                            next_low,
                            now,
                        )
                    )

            # 3. Any new item appearing in the middle + metadata refresh on existing rows.
            for idx, row in enumerate(deduped):
                vid = row["video_id"]
                if vid in existing:
                    to_update.append(
                        (
                            str(row.get("title") or "")[:500],
                            str(row.get("channel") or "")[:200],
                            row.get("duration"),
                            source_id,
                            vid,
                        )
                    )
                elif first_known <= idx <= last_known:
                    next_high += 1
                    to_insert.append(
                        (
                            source_id,
                            vid,
                            str(row.get("title") or "")[:500],
                            str(row.get("channel") or "")[:200],
                            row.get("duration"),
                            next_high,
                            now,
                        )
                    )

        if to_insert:
            conn.executemany(
                """
                INSERT OR IGNORE INTO backfill_items
                  (source_id, video_id, title, channel, duration, sort_order, added_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                to_insert,
            )
            added = len(to_insert)

        if to_update:
            conn.executemany(
                """
                UPDATE backfill_items SET
                  title=CASE WHEN ? != '' THEN ? ELSE title END,
                  channel=CASE WHEN ? != '' THEN ? ELSE channel END,
                  duration=COALESCE(?, duration)
                WHERE source_id=? AND video_id=?
                """,
                [(t, t, c, c, d, sid, vid) for (t, c, d, sid, vid) in to_update],
            )

        for row in deduped:
            reason = str(row.get("unavailable") or "").strip()
            if reason in PERMANENT_LISTING_REASONS:
                conn.execute(
                    """
                    INSERT INTO unavailable_videos (video_id, title, reason, source, noted_at)
                    VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT(video_id) DO UPDATE SET
                      title=CASE WHEN excluded.title != '' THEN excluded.title ELSE unavailable_videos.title END,
                      reason=CASE WHEN excluded.reason != '' THEN excluded.reason ELSE unavailable_videos.reason END,
                      noted_at=excluded.noted_at
                    """,
                    (
                        row["video_id"],
                        str(row.get("title") or "")[:500],
                        reason.lower(),
                        f"listing:{source_id}",
                        now,
                    ),
                )
                unavailable_marked += 1

        total = conn.execute(
            "SELECT COUNT(*) FROM backfill_items WHERE source_id=?", (source_id,)
        ).fetchone()[0]
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return {"added": added, "total": total, "unavailable_marked": unavailable_marked}


def next_backfill_candidate(data_dir: Path) -> dict | None:
    """Next unarchived, available, non-open, non-failed item across enabled sources."""
    sources = [s for s in list_backfill_sources(data_dir) if s["enabled"]]
    if not sources:
        return None
    conn = connect(data_dir)
    try:
        for source in sources:
            order_sql = "DESC" if source["order_mode"] == "newest_first" else "ASC"
            rows = conn.execute(
                f"""
                SELECT i.source_id, i.video_id, i.title, i.channel, i.duration, i.sort_order
                FROM backfill_items i
                LEFT JOIN videos v ON v.video_id = i.video_id AND v.has_video = 1
                LEFT JOIN unavailable_videos u ON u.video_id = i.video_id
                WHERE i.source_id = ?
                  AND v.video_id IS NULL
                  AND u.video_id IS NULL
                  AND NOT EXISTS (
                    SELECT 1 FROM jobs j
                    WHERE j.video_id = i.video_id AND j.status IN ('queued', 'running')
                  )
                  AND NOT EXISTS (
                    SELECT 1 FROM jobs j
                    WHERE j.video_id = i.video_id AND j.status = 'error'
                      AND NOT EXISTS (
                        SELECT 1 FROM jobs k
                        WHERE k.video_id = j.video_id AND k.created_at > j.created_at
                          AND k.status IN ('queued', 'running', 'done', 'error', 'dismissed', 'gone')
                      )
                  )
                ORDER BY i.sort_order {order_sql}
                LIMIT 25
                """,
                (source["id"],),
            ).fetchall()
            for row in rows:
                if find_video_file(data_dir, row["video_id"]) is not None:
                    continue
                return {**dict(row), "source_label": source["label"], "source_kind": source["kind"]}
        return None
    finally:
        conn.close()


def backfill_source_stats(data_dir: Path) -> list[dict]:
    """Per-source backfill progress counts against the live catalog, queue, and unavailable table."""
    sources = list_backfill_sources(data_dir)
    if not sources:
        return []
    conn = connect(data_dir)
    try:
        out = []
        for source in sources:
            sid = source["id"]
            order_sql = "DESC" if source["order_mode"] == "newest_first" else "ASC"
            row = conn.execute(
                """
                SELECT
                  COUNT(*) AS total,
                  SUM(CASE WHEN v.video_id IS NOT NULL THEN 1 ELSE 0 END) AS saved,
                  SUM(CASE WHEN v.video_id IS NULL AND u.video_id IS NOT NULL THEN 1 ELSE 0 END) AS unavailable,
                  SUM(CASE WHEN v.video_id IS NULL AND u.video_id IS NULL AND EXISTS (
                      SELECT 1 FROM jobs j WHERE j.video_id = i.video_id AND j.status IN ('queued', 'running')
                    ) THEN 1 ELSE 0 END) AS queued,
                  SUM(CASE WHEN v.video_id IS NULL AND u.video_id IS NULL AND NOT EXISTS (
                      SELECT 1 FROM jobs j WHERE j.video_id = i.video_id AND j.status IN ('queued', 'running')
                    ) AND EXISTS (
                      SELECT 1 FROM jobs j WHERE j.video_id = i.video_id AND j.status = 'error'
                        AND NOT EXISTS (
                          SELECT 1 FROM jobs k WHERE k.video_id = j.video_id AND k.created_at > j.created_at
                            AND k.status IN ('queued', 'running', 'done', 'error', 'dismissed', 'gone')
                        )
                    ) THEN 1 ELSE 0 END) AS failed
                FROM backfill_items i
                LEFT JOIN videos v ON v.video_id = i.video_id AND v.has_video = 1
                LEFT JOIN unavailable_videos u ON u.video_id = i.video_id
                WHERE i.source_id = ?
                """,
                (sid,),
            ).fetchone()
            total = int(row["total"] or 0)
            saved = int(row["saved"] or 0)
            unavailable = int(row["unavailable"] or 0)
            queued = int(row["queued"] or 0)
            failed = int(row["failed"] or 0)
            remaining = max(0, total - saved - unavailable - queued - failed)
            nxt = conn.execute(
                f"""
                SELECT i.video_id, i.title
                FROM backfill_items i
                LEFT JOIN videos v ON v.video_id = i.video_id AND v.has_video = 1
                LEFT JOIN unavailable_videos u ON u.video_id = i.video_id
                WHERE i.source_id = ?
                  AND v.video_id IS NULL
                  AND u.video_id IS NULL
                  AND NOT EXISTS (
                    SELECT 1 FROM jobs j WHERE j.video_id = i.video_id AND j.status IN ('queued', 'running')
                  )
                  AND NOT EXISTS (
                    SELECT 1 FROM jobs j WHERE j.video_id = i.video_id AND j.status = 'error'
                      AND NOT EXISTS (
                        SELECT 1 FROM jobs k WHERE k.video_id = j.video_id AND k.created_at > j.created_at
                          AND k.status IN ('queued', 'running', 'done', 'error', 'dismissed', 'gone')
                      )
                  )
                ORDER BY i.sort_order {order_sql}
                LIMIT 1
                """,
                (sid,),
            ).fetchone()
            out.append(
                {
                    **source,
                    "total": total,
                    "saved": saved,
                    "unavailable": unavailable,
                    "queued": queued,
                    "failed": failed,
                    "remaining": remaining,
                    "next_video": dict(nxt) if nxt else None,
                }
            )
        return out
    finally:
        conn.close()
