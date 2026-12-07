"""Tests for settings.json data_dir / state_dir storage path splitting."""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from yt_archive import db, download, paths
from yt_archive.settings import load_settings
from yt_archive.web.server import serve


class SettingsPathsTest(unittest.TestCase):
    def test_defaults_when_settings_missing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = load_settings(Path(tmp) / "missing.json")
            self.assertEqual(cfg["data_dir"], "")
            self.assertEqual(cfg["state_dir"], "")

    def test_rejects_non_string_data_or_state_dir(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            for key in ("data_dir", "state_dir"):
                cfg_path = Path(tmp) / f"bad_{key}.json"
                cfg_path.write_text(json.dumps({key: 123}), encoding="utf-8")
                with self.assertRaises(ValueError):
                    load_settings(cfg_path)

    def test_default_data_dir_reads_settings_and_env_precedence(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            media = Path(tmp) / "media"
            env_dir = Path(tmp) / "env_media"
            cfg_path = Path(tmp) / "settings.json"
            cfg_path.write_text(json.dumps({"data_dir": str(media)}), encoding="utf-8")

            with patch.dict(os.environ, {}, clear=False):
                os.environ.pop("YT_ARCHIVE_DATA", None)
                self.assertEqual(paths.default_data_dir(cfg_path), media)

            with patch.dict(os.environ, {"YT_ARCHIVE_DATA": str(env_dir)}, clear=False):
                self.assertEqual(paths.default_data_dir(cfg_path), env_dir)

    def test_state_dir_routes_db_bookmarklet_and_update_stamp(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            media = Path(tmp) / "media"
            state = Path(tmp) / "state"
            other = Path(tmp) / "other"
            media.mkdir()
            other.mkdir()
            cfg_path = Path(tmp) / "settings.json"
            cfg_path.write_text(
                json.dumps({"data_dir": str(media), "state_dir": str(state)}),
                encoding="utf-8",
            )

            with patch.dict(os.environ, {}, clear=False), patch("yt_archive.settings.SETTINGS_PATH", cfg_path):
                os.environ.pop("YT_ARCHIVE_DATA", None)

                # Configured data_dir routes state files to state_dir.
                self.assertEqual(paths.state_dir_for(media), state)
                self.assertEqual(db.db_path(media), state / db.DB_NAME)

                conn = db.connect(media)
                conn.close()
                self.assertTrue((state / db.DB_NAME).is_file())
                self.assertFalse((media / db.DB_NAME).exists())

                key = paths.bookmarklet_key(media)
                self.assertTrue(key)
                self.assertTrue((state / "bookmarklet.key").is_file())
                self.assertFalse((media / "bookmarklet.key").exists())

                # Update stamp also resolves inside state_dir.
                stamp = state / download.YT_DLP_UPDATE_FILE
                stamp.write_text("2026-01-01T00:00:00+00:00\nup to date\n", encoding="utf-8")
                asked, updated = download._run_yt_dlp_update(media, 86400 * 365)
                self.assertFalse(asked)
                self.assertFalse(updated)

                # Unrelated explicit data_dir stays isolated inside itself.
                self.assertEqual(paths.state_dir_for(other), other)
                self.assertEqual(db.db_path(other), other / db.DB_NAME)

    def test_serve_fails_loudly_when_configured_data_dir_missing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            missing_media = Path(tmp) / "unmounted_media"
            cfg_path = Path(tmp) / "settings.json"
            cfg_path.write_text(json.dumps({"data_dir": str(missing_media)}), encoding="utf-8")

            with patch.dict(os.environ, {}, clear=False), patch("yt_archive.settings.SETTINGS_PATH", cfg_path):
                os.environ.pop("YT_ARCHIVE_DATA", None)
                with self.assertRaises(FileNotFoundError):
                    serve(missing_media)
                self.assertFalse(missing_media.exists())


if __name__ == "__main__":
    unittest.main()
