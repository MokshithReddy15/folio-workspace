import errno
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import app
import folio_backup
from folio_backup import copy_workspace


class BackupTests(unittest.TestCase):
    def test_restore_includes_committed_wal_and_preserves_destination(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "original.sqlite"
            with patch.object(app, "DB", source):
                app.init()
                with app.db() as live:
                    live.execute("UPDATE work SET name='Before backup' WHERE id=1")
                    live.commit()
                    backup = copy_workspace(source, Path(folder) / "backup.sqlite")
                    live.execute("UPDATE work SET name='Later revision' WHERE id=1")
            with self.assertRaises(FileExistsError):
                copy_workspace(source, backup)
            restored = copy_workspace(backup, Path(folder) / "restored.sqlite")
            with patch.object(app, "DB", restored):
                response = app.app.test_client().get("/api/workspaces")
                self.assertEqual(response.json[0]["name"], "Before backup")

    def test_invalid_database_leaves_no_output(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "other.sqlite"
            with closing(sqlite3.connect(source)) as conn:
                conn.execute("CREATE TABLE unrelated (id)")
            destination = Path(folder) / "backup.sqlite"
            with self.assertRaises(ValueError):
                copy_workspace(source, destination)
            self.assertFalse(destination.exists())

    def test_permission_error_falls_back_to_exclusive_copy_and_protects_existing(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "original.sqlite"
            with patch.object(app, "DB", source):
                app.init()
                with app.db() as live:
                    live.execute("UPDATE work SET name='Fallback backup' WHERE id=1")
                    live.commit()
                    destination = Path(folder) / "backup.sqlite"
                    with patch.object(folio_backup.os, "link", side_effect=PermissionError(13, "Access is denied")):
                        backup = copy_workspace(source, destination)
            self.assertTrue(backup.exists())
            with patch.object(app, "DB", backup):
                response = app.app.test_client().get("/api/workspaces")
                self.assertEqual(response.json[0]["name"], "Fallback backup")
            with patch.object(folio_backup.os, "link", side_effect=PermissionError(13, "Access is denied")):
                with self.assertRaises(FileExistsError):
                    copy_workspace(source, destination)

            raced = Path(folder) / "raced.sqlite"

            def create_during_link_race(src, dst):
                Path(dst).write_bytes(b"pre-existing")
                raise PermissionError(13, "Access is denied")

            with patch.object(folio_backup.os, "link", side_effect=create_during_link_race):
                with self.assertRaises(FileExistsError):
                    copy_workspace(source, raced)
            self.assertEqual(raced.read_bytes(), b"pre-existing")

    def test_cross_volume_oserror_fallback_and_partial_cleanup_on_failure(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "original.sqlite"
            with patch.object(app, "DB", source):
                app.init()
            destination = Path(folder) / "exdev.sqlite"
            with patch.object(folio_backup.os, "link", side_effect=OSError(errno.EXDEV, "Invalid cross-device link")):
                copy_workspace(source, destination)
            self.assertTrue(destination.exists())

            partial = Path(folder) / "partial.sqlite"
            with (
                patch.object(folio_backup.os, "link", side_effect=PermissionError(13, "Access is denied")),
                patch.object(folio_backup.shutil, "copyfileobj", side_effect=OSError("Disk full")),
            ):
                with self.assertRaises(OSError):
                    copy_workspace(source, partial)
            self.assertFalse(partial.exists())

    def test_file_exists_from_os_link_is_not_retried_by_fallback(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "original.sqlite"
            with patch.object(app, "DB", source):
                app.init()
            destination = Path(folder) / "collision.sqlite"
            with (
                patch.object(folio_backup.os, "link", side_effect=FileExistsError("Already exists")),
                patch.object(folio_backup.shutil, "copyfileobj") as copy_mock,
            ):
                with self.assertRaises(FileExistsError):
                    copy_workspace(source, destination)
                copy_mock.assert_not_called()
