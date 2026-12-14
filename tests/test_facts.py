import tempfile
import unittest
from pathlib import Path
from unittest import mock

from mb import facts


class RealFactsOnABareSystemTest(unittest.TestCase):
    # REQ MB-14
    def test_a_missing_command_means_nothing_installed_not_a_crash(self):
        self.assertEqual(facts._out(["definitely-not-an-installed-command-xyz"]), "")

    # REQ MB-14
    def test_missing_snap_and_flatpak_give_empty_sets(self):
        real = facts.RealFacts()
        original = facts._out
        facts._out = lambda argv: original(["definitely-not-an-installed-command-xyz"])
        self.addCleanup(setattr, facts, "_out", original)
        self.assertEqual(real.snaps(), set())
        self.assertEqual(real.flatpaks(), set())
        self.assertEqual(real.apt_available(["git"]), set())


POLICY = """git:
  Installed: (none)
  Candidate: 1:2.43.0-1
  Version table:
     1:2.43.0-1 500
ghostpkg:
  Installed: (none)
  Candidate: (none)
  Version table:
curl:
  Installed: 8.5.0
  Candidate: 8.5.0
"""

SNAPS = """Name     Version  Rev   Tracking       Publisher   Notes
core22   20240111 1380  latest/stable  canonical**  base
snapd    2.61     1000  latest/stable  canonical**  snapd
spotify  1.2.3    50    latest/stable  spotify**    -
code     1.85     120   latest/stable  vscode**     classic
short    1        2
"""


class ParsersTest(unittest.TestCase):
    """What RealFacts makes of the text the system tools print (the tools' output is canned; the parsing is real)."""

    def facts_with(self, outputs):
        real = facts.RealFacts()
        calls = []

        def fake(argv):
            calls.append(argv)
            return outputs.get(argv[0], "")
        patcher = mock.patch.object(facts, "_out", fake)
        patcher.start()
        self.addCleanup(patcher.stop)
        return real, calls

    # REQ MB-5
    def test_apt_manual_packages_are_one_per_line_without_blanks(self):
        real, calls = self.facts_with({"apt-mark": "git\n\n  curl  \n"})
        self.assertEqual(real.apt_installed(), {"git", "curl"})
        self.assertEqual(calls, [["apt-mark", "showmanual"]])

    # REQ MB-5
    def test_a_package_is_available_only_with_a_real_candidate(self):
        real, _ = self.facts_with({"apt-cache": POLICY})
        self.assertEqual(real.apt_available(["git", "ghostpkg", "curl"]), {"git", "curl"})

    # REQ MB-5
    def test_apt_policy_is_asked_in_chunks_of_200_names(self):
        real, calls = self.facts_with({"apt-cache": ""})
        real.apt_available([f"p{i:04d}" for i in range(401)])
        self.assertEqual([len(c) - 2 for c in calls], [200, 200, 1])
        self.assertEqual(calls[0][:2], ["apt-cache", "policy"])
        self.assertEqual(calls[1][2], "p0200")

    # REQ MB-13
    def test_snaps_skip_the_header_bases_and_short_lines_and_mark_classic(self):
        real, _ = self.facts_with({"snap": SNAPS})
        self.assertEqual(real.snaps(), {"spotify", "code classic"})

    # REQ MB-13
    def test_flatpaks_are_listed_one_per_line(self):
        real, calls = self.facts_with({"flatpak": "org.a.App\n\norg.b.App \n"})
        self.assertEqual(real.flatpaks(), {"org.a.App", "org.b.App"})
        self.assertIn("--system", calls[0])

    # REQ MB-8
    def test_git_remote_is_the_trimmed_origin_url_or_none(self):
        real, calls = self.facts_with({"git": "git@example.com:x/y.git\n"})
        self.assertEqual(real.git_remote("/some/repo"), "git@example.com:x/y.git")
        self.assertEqual(calls[0], ["git", "-C", "/some/repo", "remote", "get-url", "origin"])
        real, _ = self.facts_with({"git": "\n"})
        self.assertIsNone(real.git_remote("/some/repo"))


class RealHelpersTest(unittest.TestCase):
    """Real commands that cannot change anything, and a scratch folder."""

    # REQ MB-14
    def test_output_of_a_command_is_kept_only_when_it_succeeds(self):
        self.assertEqual(facts._out(["echo", "hi"]), "hi\n")
        self.assertEqual(facts._out(["sh", "-c", "echo partial; exit 3"]), "")

    # REQ MB-5
    def test_check_is_true_for_exit_0_and_false_otherwise_and_sees_the_user_bin_first(self):
        real = facts.RealFacts()
        self.assertTrue(real.check("true"))
        self.assertFalse(real.check("false"))
        self.assertFalse(real.check("exit 7"))
        self.assertIn(f"{Path.home()}/.local/bin:", _path_seen_by_check(real))

    # REQ MB-5
    def test_file_helpers_return_none_instead_of_raising(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            (d / "f").write_bytes(b"data")
            (d / "l").symlink_to("f")
            real = facts.RealFacts()
            self.assertEqual(real.read(d / "f"), b"data")
            self.assertIsNone(real.read(d / "missing"))
            self.assertTrue(real.exists(d / "l"))
            (d / "dangling").symlink_to("nowhere")
            self.assertTrue(real.exists(d / "dangling"))     # lexists: a dangling link still counts as present
            self.assertFalse(real.exists(d / "missing"))
            self.assertEqual(real.readlink(d / "l"), "f")
            self.assertIsNone(real.readlink(d / "f"))


def _path_seen_by_check(real):
    import subprocess
    with mock.patch.object(subprocess, "run") as run:
        run.return_value.returncode = 0
        real.check("anything")
        return run.call_args.kwargs["env"]["PATH"]


if __name__ == "__main__":
    unittest.main()
