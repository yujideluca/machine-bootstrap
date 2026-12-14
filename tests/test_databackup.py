import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from mb import databackup as db


class DataBackupTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.home = self.root / "home"
        (self.home / "Documents").mkdir(parents=True)
        (self.home / "Documents/a.txt").write_text("hello")
        self.target = self.root / "ssd"
        self.target.mkdir()

    # REQ MB-11
    def test_refuses_a_target_that_is_not_a_mount_point(self):
        with self.assertRaises(db.DataBackupError) as cm:
            db.preflight(self.home, ["Documents"], self.target, is_mount=lambda p: False, free=lambda p: 10**12)
        self.assertIn("not a mounted", str(cm.exception))

    # REQ MB-11
    def test_refuses_when_free_space_is_too_small(self):
        with self.assertRaises(db.DataBackupError) as cm:
            db.preflight(self.home, ["Documents"], self.target, is_mount=lambda p: True, free=lambda p: 1)
        self.assertIn("space", str(cm.exception))

    # REQ MB-11
    def test_passes_with_room_and_a_mount(self):
        need = db.preflight(self.home, ["Documents"], self.target, is_mount=lambda p: True, free=lambda p: 10**9)
        self.assertGreaterEqual(need, 5)

    # REQ MB-11
    def test_rsync_command_never_deletes(self):
        argv = db.rsync_argv(self.home / "Documents", self.target / "machine-bootstrap/home")
        self.assertFalse([a for a in argv if a.startswith("--delete")])
        self.assertIn("--archive", argv)

    # REQ MB-11
    def test_destination_keeps_the_full_relative_path(self):
        (self.home / "dev/quiz-backups").mkdir(parents=True)
        self.assertEqual(db.dest_for(self.home, self.home / "dev/quiz-backups", self.target),
                         self.target / "machine-bootstrap/home/dev/quiz-backups")

    # REQ MB-11
    def test_verify_compares_by_checksum_and_changes_nothing(self):
        argv = db.verify_argv(self.home / "Documents", self.target / "x")
        self.assertIn("--dry-run", argv)
        self.assertIn("--checksum", argv)
        self.assertFalse([a for a in argv if a.startswith("--delete")])

    # REQ MB-11
    def test_missing_source_dirs_are_skipped_with_a_note(self):
        notes = []
        srcs = db.existing_sources(self.home, ["Documents", "Nope"], notes.append)
        self.assertEqual([p.name for p in srcs], ["Documents"])
        self.assertTrue(any("Nope" in n for n in notes))


    # REQ MB-11
    def test_free_space_limit_is_the_data_plus_one_percent_plus_one_byte(self):
        (self.home / "Documents/big").write_bytes(b"x" * 1000)    # 1005 bytes in all: 1005 + 10 + 1 = 1016
        mount = lambda p: True
        db.preflight(self.home, ["Documents"], self.target, is_mount=mount, free=lambda p: 1016)
        with self.assertRaises(db.DataBackupError):
            db.preflight(self.home, ["Documents"], self.target, is_mount=mount, free=lambda p: 1015)


@mock.patch.object(db, "preflight", lambda *a, **k: 5)     # a temp folder is no mount point; everything else is real: rsync runs
class DataBackupRealRsyncTest(unittest.TestCase):
    """Runs the real rsync between two temp folders (nothing outside them is touched)."""
    setUp = DataBackupTest.setUp

    def copy_of(self, rel):
        return self.target / "machine-bootstrap/home" / rel

    # REQ MB-11
    def test_copy_then_verify_passes_and_a_changed_file_is_reported(self):
        db.run(self.home, ["Documents"], self.target, log=lambda m: None)
        self.assertEqual(self.copy_of("Documents/a.txt").read_text(), "hello")
        db.run(self.home, ["Documents"], self.target, log=lambda m: None, verify=True)
        self.copy_of("Documents/a.txt").write_text("HELLO")
        with self.assertRaises(db.DataBackupError) as cm:
            db.run(self.home, ["Documents"], self.target, log=lambda m: None, verify=True)
        self.assertIn("copy differs", str(cm.exception))
        self.assertEqual(self.copy_of("Documents/a.txt").read_text(), "HELLO")    # verify never repairs

    # REQ MB-11
    def test_nothing_is_deleted_on_the_drive_and_an_overwritten_file_keeps_its_old_version(self):
        db.run(self.home, ["Documents"], self.target, log=lambda m: None)
        self.copy_of("Documents/only-on-drive.txt").write_text("keep me")
        (self.home / "Documents/a.txt").write_text("second version")
        db.run(self.home, ["Documents"], self.target, log=lambda m: None)
        self.assertEqual(self.copy_of("Documents/only-on-drive.txt").read_text(), "keep me")
        self.assertEqual(self.copy_of("Documents/a.txt").read_text(), "second version")
        old = list((self.target / "machine-bootstrap/versions").glob("*/Documents/a.txt"))
        self.assertEqual([p.read_text() for p in old], ["hello"])

    # REQ MB-11
    @unittest.skipIf(os.geteuid() == 0, "root can read an unreadable file")
    def test_an_rsync_error_is_raised_not_swallowed(self):
        bad = self.home / "Documents/unreadable"
        bad.write_text("x")
        bad.chmod(0)
        self.addCleanup(bad.chmod, 0o600)
        with self.assertRaises(db.DataBackupError) as cm:
            db.run(self.home, ["Documents"], self.target, log=lambda m: None)
        self.assertIn("rsync reported errors in: Documents", str(cm.exception))


if __name__ == "__main__":
    unittest.main()
