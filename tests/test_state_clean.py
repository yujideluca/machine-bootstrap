import re
import unittest
from pathlib import Path

from mb.scan import find_secrets

STATE = Path(__file__).resolve().parent.parent / "state"


class StateIsCleanTest(unittest.TestCase):
    # REQ MB-3
    def test_no_secret_material_in_state(self):
        bad = []
        for p in STATE.rglob("*"):
            if p.is_file() and not p.is_symlink():
                hits = find_secrets(p.read_text(errors="replace"))
                if hits:
                    bad.append(f"{p.relative_to(STATE)}: {hits}")
        self.assertEqual(bad, [])

    # REQ MB-17
    def test_no_recent_file_list_in_state(self):
        bad = []
        for p in STATE.rglob("*rc"):
            if p.is_file() and not p.is_symlink() and p.parent.name == ".config":
                for n, line in enumerate(p.read_text(errors="replace").splitlines(), 1):
                    if re.match(r"\[Recent|(Recent (Files|URLs)|lastImageSave(As)?Location)(\[\$e\])?=", line):
                        bad.append(f"{p.relative_to(STATE)}:{n}")
        self.assertEqual(bad, [])


if __name__ == "__main__":
    unittest.main()
