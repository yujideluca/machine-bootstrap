import contextlib
import io
import os
import shutil
import socket
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from mb import cli, secrets_backup as sb


PW = "test-passphrase-123"


@unittest.skipUnless(shutil.which("gpg"), "gpg not installed")
class SecretsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.home = self.root / "home"
        (self.home / ".ssh").mkdir(parents=True)
        (self.home / ".ssh/id_ed25519").write_text("PRIVATE-KEY-BODY-123\n")
        (self.home / ".ssh/id_ed25519").chmod(0o600)
        (self.home / ".config/gh").mkdir(parents=True)
        (self.home / ".config/gh/hosts.yml").write_text("oauth_token: zzz-secret-token\n")
        self.dest = self.root / "dest"
        self.dest.mkdir()
        self.gnupg = self.root / "gnupghome"
        self.gnupg.mkdir(mode=0o700)
        os.environ["GNUPGHOME"] = str(self.gnupg)
        self.addCleanup(os.environ.pop, "GNUPGHOME", None)

    paths = [".ssh", ".config/gh", ".missing-thing"]

    # REQ MB-9
    def test_archive_is_encrypted_and_round_trips(self):
        out = sb.create(self.home, self.paths, [self.dest], PW)
        archive = out[0]
        raw = archive.read_bytes()
        self.assertNotIn(b"PRIVATE-KEY-BODY", raw)
        self.assertNotIn(b"zzz-secret-token", raw)
        self.assertFalse(list(self.dest.glob("*.tar")), "no plaintext archive may be left behind")
        names = sb.list_members(archive, PW)
        self.assertIn(".ssh/id_ed25519", names)
        self.assertIn(".config/gh/hosts.yml", names)

    # REQ MB-9
    def test_missing_paths_are_reported_not_fatal(self):
        out = sb.create(self.home, self.paths, [self.dest], PW)
        self.assertEqual(out.missing, [".missing-thing"])
        self.assertTrue(out[0].exists())

    # REQ MB-9
    def test_wrong_passphrase_fails_and_target_must_exist(self):
        archive = sb.create(self.home, self.paths, [self.dest], PW)[0]
        with self.assertRaises(sb.SecretsError):
            sb.list_members(archive, "a-wrong-passphrase")
        with self.assertRaises(sb.SecretsError):
            sb.create(self.home, self.paths, [self.root / "no-such-dir"], PW)

    # REQ MB-9
    def test_short_passphrase_is_refused(self):
        with self.assertRaises(sb.SecretsError):
            sb.create(self.home, self.paths, [self.dest], "short")
        self.assertEqual(list(self.dest.iterdir()), [])

    # REQ MB-9
    def test_copies_are_identical_in_every_target(self):
        d2 = self.root / "dest2"
        d2.mkdir()
        a, b = sb.create(self.home, self.paths, [self.dest, d2], PW)
        self.assertEqual(a.read_bytes(), b.read_bytes())

    # REQ MB-10
    def test_restore_sets_owner_only_permissions(self):
        archive = sb.create(self.home, self.paths, [self.dest], PW)[0]
        new_home = self.root / "newhome"
        new_home.mkdir()
        sb.restore(archive, PW, new_home)
        self.assertEqual((new_home / ".ssh").stat().st_mode & 0o777, 0o700)
        self.assertEqual((new_home / ".ssh/id_ed25519").stat().st_mode & 0o777, 0o600)
        self.assertEqual((new_home / ".ssh/id_ed25519").read_text(), "PRIVATE-KEY-BODY-123\n")
        self.assertEqual((new_home / ".config/gh/hosts.yml").stat().st_mode & 0o077, 0)

    # REQ MB-10
    def test_restore_refuses_to_overwrite_unless_asked(self):
        archive = sb.create(self.home, self.paths, [self.dest], PW)[0]
        new_home = self.root / "newhome"
        (new_home / ".ssh").mkdir(parents=True)
        (new_home / ".ssh/id_ed25519").write_text("existing\n")
        with self.assertRaises(sb.SecretsError):
            sb.restore(archive, PW, new_home)
        self.assertEqual((new_home / ".ssh/id_ed25519").read_text(), "existing\n")
        sb.restore(archive, PW, new_home, force=True)
        self.assertEqual((new_home / ".ssh/id_ed25519").read_text(), "PRIVATE-KEY-BODY-123\n")
        self.assertTrue(list((new_home / ".ssh").glob("id_ed25519.mb-bak-*")))

    # REQ MB-10
    def test_unsafe_member_names_are_rejected(self):
        self.assertFalse(sb.safe_member("../evil"))
        self.assertFalse(sb.safe_member("/etc/passwd"))
        self.assertTrue(sb.safe_member(".ssh/id_ed25519"))

    # REQ MB-9
    def test_passphrase_of_exactly_twelve_characters_is_accepted_and_eleven_is_not(self):
        sb.create(self.home, self.paths, [self.dest], "x" * 12)
        with self.assertRaises(sb.SecretsError):
            sb.create(self.home, self.paths, [self.dest], "x" * 11)

    # REQ MB-10
    def test_restore_names_what_it_put_back_and_tightens_a_loose_ssh_folder(self):
        archive = sb.create(self.home, self.paths, [self.dest], PW)[0]
        new_home = self.root / "newhome"
        (new_home / ".ssh").mkdir(parents=True)
        (new_home / ".ssh").chmod(0o755)
        names = sb.restore(archive, PW, new_home)
        self.assertEqual(sorted(names), sorted(sb.list_members(archive, PW)))
        self.assertIn(".ssh/id_ed25519", names)
        self.assertEqual((new_home / ".ssh").stat().st_mode & 0o777, 0o700)
        self.assertEqual((new_home / ".config/gh").stat().st_mode & 0o777, 0o700)

    # REQ MB-10
    def test_an_archive_with_a_link_or_an_escaping_name_is_refused_before_anything_is_written(self):
        for kind in ("link", "escape"):
            buf = io.BytesIO()
            with tarfile.open(fileobj=buf, mode="w") as tar:
                ok = tarfile.TarInfo("fine.txt")
                ok.size = 2
                tar.addfile(ok, io.BytesIO(b"hi"))
                if kind == "link":
                    bad = tarfile.TarInfo("a-link")
                    bad.type, bad.linkname = tarfile.SYMTYPE, "/etc/passwd"
                    tar.addfile(bad)
                else:
                    bad = tarfile.TarInfo("../escaped.txt")
                    bad.size = 1
                    tar.addfile(bad, io.BytesIO(b"x"))
            archive = self.root / f"{kind}.tar.gpg"
            archive.write_bytes(sb._gpg(["--symmetric", "--output", "-"], buf.getvalue(), PW))
            new_home = self.root / f"home-{kind}"
            new_home.mkdir()
            with self.assertRaises(sb.SecretsError) as cm:
                sb.restore(archive, PW, new_home)
            self.assertIn("unsafe entry", str(cm.exception))
            self.assertEqual(list(new_home.iterdir()), [], "nothing may be written before every entry is checked")
            self.assertFalse((self.root / "escaped.txt").exists())

    def _round_trip(self, paths=None):
        out = sb.create(self.home, paths or self.paths, [self.dest], PW)
        new_home = self.root / "newhome"
        new_home.mkdir()
        sb.restore(out[0], PW, new_home)
        return out, new_home

    # REQ MB-9
    def test_links_are_left_out_and_named_and_the_archive_still_restores(self):
        outside = self.root / "outside"
        outside.write_text("not part of the backup\n")
        (self.home / ".ssh/inner").symlink_to("id_ed25519")
        (self.home / ".ssh/outer").symlink_to(outside)
        (self.home / ".ssh/dangling").symlink_to("gone")
        (self.home / "linked-folder").symlink_to(self.home / ".config")
        out, new_home = self._round_trip([".ssh", ".config/gh", "linked-folder"])
        self.assertEqual(sorted(out.left_out), [
            (".ssh/dangling", "symbolic link"), (".ssh/inner", "symbolic link"),
            (".ssh/outer", "symbolic link"), ("linked-folder", "symbolic link")])
        self.assertEqual(out.incomplete, out.left_out)
        self.assertRegex(out[0].name, r"^mb-secrets-\d{8}-\d{6}-INCOMPLETE\.tar\.gpg$")
        self.assertEqual((new_home / ".ssh/id_ed25519").read_text(), "PRIVATE-KEY-BODY-123\n")
        self.assertFalse(os.path.lexists(new_home / ".ssh/outer"))
        self.assertFalse(os.path.lexists(new_home / "linked-folder"))

    # REQ MB-9
    def test_sockets_and_pipes_are_named_not_dropped_silently(self):
        os.mkfifo(self.home / ".ssh/pipe")
        with socket.socket(socket.AF_UNIX) as s:
            old = os.getcwd()
            os.chdir(self.home / ".ssh")  # a socket path has a short length limit
            try:
                s.bind("sock")
            finally:
                os.chdir(old)
            out, _ = self._round_trip()
        self.assertEqual(sorted(out.left_out), [(".ssh/pipe", "named pipe"), (".ssh/sock", "socket")])
        self.assertEqual(out.incomplete, [], "a socket or pipe holds no saved data")
        self.assertNotIn("INCOMPLETE", out[0].name)

    # REQ MB-9
    def test_hard_linked_files_are_saved_as_two_full_files(self):
        os.link(self.home / ".ssh/id_ed25519", self.home / ".ssh/same-key")
        out, new_home = self._round_trip()
        self.assertEqual(out.left_out, [])
        for name in ("id_ed25519", "same-key"):
            self.assertEqual((new_home / ".ssh" / name).read_text(), "PRIVATE-KEY-BODY-123\n")

    # REQ MB-10
    def test_a_read_only_folder_restores_with_its_files_also_over_itself(self):
        gh = self.home / ".config/gh"
        gh.chmod(0o500)
        self.addCleanup(gh.chmod, 0o700)
        out, new_home = self._round_trip()
        self.addCleanup((new_home / ".config/gh").chmod, 0o700)
        self.assertEqual((new_home / ".config/gh").stat().st_mode & 0o777, 0o500)
        sb.restore(out[0], PW, new_home, force=True)
        self.assertEqual((new_home / ".config/gh").stat().st_mode & 0o777, 0o500)
        self.assertIn("zzz-secret-token", (new_home / ".config/gh/hosts.yml").read_text())

    # REQ MB-9
    def test_a_path_that_restore_would_refuse_stops_the_backup_before_anything_is_written(self):
        (self.root / "beside").write_text("x\n")
        for bad in ("../beside", str(self.root / "beside"), "."):
            with self.assertRaises(sb.SecretsError):
                sb.create(self.home, [".ssh", bad], [self.dest], PW)
        self.assertEqual(list(self.dest.iterdir()), [])

    # REQ MB-9
    def test_the_command_does_not_say_verified_when_something_was_left_out(self):
        cfg = self.root / "mb.toml"
        cfg.write_text('[secrets]\npaths = [".ssh"]\n')
        argv = ["--config", str(cfg), "secrets-backup", "--to", str(self.dest)]

        def run():
            out, err = io.StringIO(), io.StringIO()
            with mock.patch.dict(os.environ, HOME=str(self.home)), mock.patch("getpass.getpass", return_value=PW), \
                    contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = cli.main(argv)
            for f in self.dest.iterdir():
                f.unlink()
            return code, out.getvalue() + err.getvalue()

        code, text = run()
        self.assertEqual(code, 0, text)
        self.assertIn("written and verified", text)
        os.mkfifo(self.home / ".ssh/pipe")
        code, text = run()
        self.assertEqual(code, 0, text)
        self.assertIn("written and verified", text)
        self.assertNotIn("INCOMPLETE", text)
        self.assertIn("holds no saved data, not in the archive (named pipe): .ssh/pipe", text)
        (self.home / ".ssh/link").symlink_to("id_ed25519")
        code, text = run()
        self.assertEqual(code, 1, text)
        self.assertNotIn("written and verified", text)
        self.assertIn("written, INCOMPLETE", text)
        self.assertIn("NOT SAVED (symbolic link): .ssh/link", text)
        self.assertIn("-INCOMPLETE.tar.gpg", text)
        self.assertNotIn("NOT SAVED (named pipe)", text)

    # REQ MB-9
    def test_only_entries_without_data_leave_a_backup_complete(self):
        made = sb.Written()
        made.left_out = [("a", "socket"), ("b", "named pipe"), ("c", "device"), ("d", "special file")]
        self.assertEqual([("c", "device"), ("d", "special file")], made.incomplete)

    def test_verification_refuses_an_entry_that_restore_would_refuse(self):
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w") as tar:
            link = tarfile.TarInfo(".ssh/link")
            link.type, link.linkname = tarfile.SYMTYPE, "id_ed25519"
            tar.addfile(link)
        with mock.patch.object(sb, "_tar_bytes", return_value=(buf.getvalue(), [], [])):
            with self.assertRaises(sb.SecretsError) as cm:
                sb.create(self.home, self.paths, [self.dest], PW)
        self.assertIn("restore would refuse", str(cm.exception))

    # REQ MB-9
    def test_checksum_helper_is_a_real_sha256(self):
        f = self.root / "f"
        f.write_bytes(b"abc")
        self.assertEqual(sb._sha(f), "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad")


if __name__ == "__main__":
    unittest.main()
