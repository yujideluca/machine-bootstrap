import tempfile
import unittest
from pathlib import Path

from mb.capture import capture, drift
from mb.config import Config
from tests.fakes import FakeFacts


def make_config(**over):
    base = dict(
        home_files=[".bashrc", ".gitconfig"], home_dirs=[".config/autostart"],
        etc_portable=["/etc/hostname-x"], etc_hardware=["/etc/modprobe.d/nvidia.conf"],
        apt_sources=[], skip_globs=["*.bak*", "*.pre-*"], max_file_bytes=1000,
        hardware_packages=["nvidia-*", "linux-*"], repos_root="~/dev",
    )
    base.update(over)
    return Config(**base)


class CaptureTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name) / "home"
        self.home.mkdir()
        self.state = Path(self.tmp.name) / "state"

    def facts(self, **kw):
        return FakeFacts(self.home, **kw)

    def put(self, rel, text):
        p = self.home / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
        return p

    # REQ MB-1
    def test_package_lists_are_sorted_and_stable(self):
        f = self.facts(apt=["zsh", "git", "curl"], snaps=["spotify", "code"], flatpaks=["org.b", "org.a"])
        capture(f, make_config(), self.state)
        first = {p.name: p.read_text() for p in self.state.iterdir() if p.is_file()}
        self.assertEqual(first["apt-manual.txt"].split(), ["curl", "git", "zsh"])
        self.assertEqual(first["snap.txt"].split(), ["code", "spotify"])
        self.assertEqual(first["flatpak.txt"].split(), ["org.a", "org.b"])
        capture(f, make_config(), self.state)
        second = {p.name: p.read_text() for p in self.state.iterdir() if p.is_file()}
        self.assertEqual(first, second)

    # REQ MB-2
    def test_only_allow_listed_files_are_copied(self):
        self.put(".bashrc", "alias x=y\n")
        self.put(".not_listed", "private\n")
        self.put(".config/autostart/a.desktop", "[Desktop Entry]\n")
        self.put(".config/other/b", "x")
        capture(self.facts(), make_config(), self.state)
        copied = sorted(str(p.relative_to(self.state / "home")) for p in (self.state / "home").rglob("*") if p.is_file())
        self.assertEqual(copied, [".bashrc", ".config/autostart/a.desktop"])

    # REQ MB-2
    def test_skip_globs_and_size_cap(self):
        self.put(".config/autostart/a.desktop", "ok")
        self.put(".config/autostart/a.desktop.bak-1", "old")
        self.put(".config/autostart/big", "x" * 5000)
        report = capture(self.facts(), make_config(), self.state)
        names = sorted(p.name for p in (self.state / "home" / ".config/autostart").iterdir())
        self.assertEqual(names, ["a.desktop"])
        self.assertTrue(any("big" in s for s in report.skipped))

    # REQ MB-3
    def test_file_with_a_secret_is_refused(self):
        self.put(".bashrc", "export GH=ghp_" + "c" * 36 + "\n")
        self.put(".gitconfig", "[user]\nname = x\n")
        report = capture(self.facts(), make_config(), self.state)
        self.assertFalse((self.state / "home" / ".bashrc").exists())
        self.assertTrue((self.state / "home" / ".gitconfig").exists())
        self.assertEqual([r.split(":")[0] for r in report.refused], [".bashrc"])
        for p in self.state.rglob("*"):
            if p.is_file():
                self.assertNotIn("ghp_", p.read_text(errors="replace"))

    # REQ MB-2
    def test_removed_file_disappears_from_state(self):
        self.put(".bashrc", "a")
        capture(self.facts(), make_config(), self.state)
        (self.home / ".bashrc").unlink()
        capture(self.facts(), make_config(), self.state)
        self.assertFalse((self.state / "home" / ".bashrc").exists())

    # REQ MB-12
    def test_drift_reports_new_removed_and_changed(self):
        self.put(".bashrc", "v1")
        capture(self.facts(apt=["git", "curl"]), make_config(), self.state)
        (self.home / ".bashrc").write_text("v2")
        d = drift(self.facts(apt=["git", "vim"]), make_config(), self.state)
        self.assertIn("apt + vim", d)
        self.assertIn("apt - curl", d)
        self.assertIn("changed .bashrc", d)

    # REQ MB-12
    def test_no_drift_right_after_capture(self):
        self.put(".bashrc", "v1")
        capture(self.facts(apt=["git"]), make_config(), self.state)
        self.assertEqual(drift(self.facts(apt=["git"]), make_config(), self.state), [])

    # REQ MB-2
    def test_symlinks_are_kept_as_links_not_followed(self):
        d = self.home / ".config/autostart"
        d.mkdir(parents=True)
        (d / "link").symlink_to("/etc/passwd")
        capture(self.facts(), make_config(), self.state)
        copied = self.state / "home" / ".config/autostart/link"
        self.assertTrue(copied.is_symlink())
        self.assertEqual(str(copied.readlink()), "/etc/passwd")


RECENT_OKULAR = """[General]
ShowSidebar=true

[Recent Files]
File1[$e]=$HOME/Documents/secret-name-one.pdf
Name1[$e]=secret-name-one.pdf

[MainWindow]
Height=1002
"""

RECENT_SPECTACLE = """[ImageSave]
lastImageSaveAsLocation=file:$HOME/Pictures/private-folder/shot.png
lastImageSaveLocation=file:$HOME/Pictures/private-folder/
quality=90

[KFileDialog Settings]
Recent Files[$e]=file:$HOME/Downloads/private-file.zip
Recent URLs[$e]=file:$HOME/Downloads/
detailViewIconSize=16
"""


class RecentListsTest(unittest.TestCase):
    setUp, facts, put = CaptureTest.setUp, CaptureTest.facts, CaptureTest.put   # the same scratch home and state, without re-running CaptureTest's tests

    def captured(self, rel):
        return (self.state / "home" / rel).read_text()

    # REQ MB-17
    def test_recent_files_section_is_left_out_and_the_rest_kept(self):
        self.put(".config/okularrc", RECENT_OKULAR)
        capture(self.facts(), make_config(home_files=[".config/okularrc"]), self.state)
        got = self.captured(".config/okularrc")
        self.assertNotIn("secret-name", got)
        self.assertNotIn("Recent", got)
        self.assertEqual(got, "[General]\nShowSidebar=true\n\n[MainWindow]\nHeight=1002\n")

    # REQ MB-17
    def test_recent_keys_and_last_saved_folders_are_left_out(self):
        self.put(".config/spectaclerc", RECENT_SPECTACLE)
        capture(self.facts(), make_config(home_files=[".config/spectaclerc"]), self.state)
        got = self.captured(".config/spectaclerc")
        for word in ("private", "Recent", "lastImageSave"):
            self.assertNotIn(word, got)
        self.assertEqual(got, "[ImageSave]\nquality=90\n\n[KFileDialog Settings]\ndetailViewIconSize=16\n")

    # REQ MB-17
    def test_a_file_that_is_not_a_settings_file_is_copied_unchanged(self):
        text = "Recent Files=keep this line\n[Recent Files]\nFile1=keep\n"
        self.put(".bashrc", text)
        self.put(".config/autostart/x.desktop", text)
        capture(self.facts(), make_config(), self.state)
        self.assertEqual(self.captured(".bashrc"), text)
        self.assertEqual(self.captured(".config/autostart/x.desktop"), text)

    # REQ MB-17
    def test_settings_file_without_recent_lists_is_byte_identical_and_keeps_its_mode(self):
        text = "[General]\nA=1\r\nB=2\n"
        p = self.put(".config/dolphinrc", text)
        p.chmod(0o600)
        capture(self.facts(), make_config(home_files=[".config/dolphinrc"]), self.state)
        out = self.state / "home" / ".config/dolphinrc"
        self.assertEqual(out.read_bytes(), text.encode())
        self.assertEqual(out.stat().st_mode & 0o777, 0o600)

    # REQ MB-17
    def test_a_settings_file_that_is_not_utf8_is_copied_as_it_is(self):
        p = self.home / ".config/oddrc"
        p.parent.mkdir(parents=True)
        p.write_bytes(b"[Recent Files]\nFile1=\xff\xfe\n")
        capture(self.facts(), make_config(home_files=[".config/oddrc"]), self.state)
        self.assertEqual((self.state / "home" / ".config/oddrc").read_bytes(), p.read_bytes())

    # REQ MB-17, MB-12
    def test_a_new_recent_file_is_not_drift(self):
        self.put(".config/okularrc", RECENT_OKULAR)
        cfg = make_config(home_files=[".config/okularrc"])
        capture(self.facts(), cfg, self.state)
        self.put(".config/okularrc", RECENT_OKULAR.replace("name-one", "name-two"))
        self.assertEqual(drift(self.facts(), cfg, self.state), [])
        self.put(".config/okularrc", RECENT_OKULAR.replace("Height=1002", "Height=900"))
        self.assertEqual(drift(self.facts(), cfg, self.state), ["changed .config/okularrc"])


class RemotesFacts(FakeFacts):
    def __init__(self, home, remotes):
        super().__init__(home)
        self.remotes = remotes     # folder name -> git remote url

    def git_remote(self, path):
        return self.remotes.get(Path(path).name)


class CaptureEdgesTest(unittest.TestCase):
    """Boundaries the first mutation run found untested (2026-12-14)."""
    setUp, facts, put = CaptureTest.setUp, CaptureTest.facts, CaptureTest.put

    # REQ MB-2
    def test_a_file_of_exactly_the_size_cap_is_copied_and_one_byte_more_is_not(self):
        self.put(".config/autostart/exact", "x" * 1000)
        self.put(".config/autostart/over", "x" * 1001)
        report = capture(self.facts(), make_config(), self.state)
        names = sorted(p.name for p in (self.state / "home" / ".config/autostart").iterdir())
        self.assertEqual(names, ["exact"])
        self.assertEqual(len(report.skipped), 1)

    # REQ MB-2
    def test_a_folder_named_in_skip_globs_is_not_entered(self):
        self.put(".config/autostart/keep.desktop", "ok")
        self.put(".config/autostart/synced/uuid/file", "volatile")
        capture(self.facts(), make_config(skip_globs=["synced"]), self.state)
        found = sorted(str(p.relative_to(self.state / "home")) for p in (self.state / "home").rglob("*") if p.is_file())
        self.assertEqual(found, [".config/autostart/keep.desktop"])

    # REQ MB-2
    def test_a_symlinked_folder_is_recorded_as_a_link_and_its_content_is_not_copied(self):
        outside = Path(self.tmp.name) / "outside"
        outside.mkdir()
        (outside / "secret-looking-file").write_text("not in the allow-list")
        d = self.home / ".config/autostart"
        d.mkdir(parents=True)
        (d / "dirlink").symlink_to(outside)
        capture(self.facts(), make_config(), self.state)
        copied = self.state / "home" / ".config/autostart/dirlink"
        self.assertTrue(copied.is_symlink())
        self.assertEqual(Path(copied.readlink()), outside)
        self.assertEqual([p for p in (self.state / "home").rglob("secret-looking-file")], [])

    # REQ MB-8
    def test_repositories_with_a_remote_are_listed_and_those_without_are_reported(self):
        for name in ("with-remote", "no-remote"):
            (self.home / "dev" / name / ".git").mkdir(parents=True)
        facts = RemotesFacts(self.home, {"with-remote": "git@example.com:x/with-remote.git"})
        report = capture(facts, make_config(), self.state)
        self.assertEqual((self.state / "repos.txt").read_text(), "dev/with-remote\tgit@example.com:x/with-remote.git\n")
        self.assertEqual(report.local_only, ["dev/no-remote"])


if __name__ == "__main__":
    unittest.main()
