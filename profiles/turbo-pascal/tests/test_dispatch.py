"""Verify Exhume's shared tools/match.py, merge.py, gate.py, and fingerprint.py dispatch for turbo-pascal."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest

EXHUME = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
TESTS = os.path.dirname(os.path.abspath(__file__))
if TESTS not in sys.path:
    sys.path.insert(0, TESTS)
import synthetic_tp


class DispatchTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="exhume-tp-dispatch-")
        self.cfg_path = os.path.join(self.tmp, "exhume.toml")
        with open(self.cfg_path, "w") as f:
            f.write(textwrap.dedent("""\
                [project]
                name = "t"
                [toolchain]
                profile = "turbo-pascal"
            """))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_tool(self, tool: str, *args: str):
        return subprocess.run(
            [sys.executable, os.path.join(EXHUME, "tools", tool), "--config", self.cfg_path, *args],
            capture_output=True, text=True,
        )

    def test_match_dispatches(self):
        r = self.run_tool("match.py")
        self.assertEqual(r.returncode, 0)
        self.assertIn("Match Turbo Pascal unit(s)", r.stdout + r.stderr)

    def test_merge_dispatches(self):
        r = self.run_tool("merge.py")
        self.assertEqual(r.returncode, 0)
        self.assertIn("Accept a matched Turbo Pascal unit", r.stdout + r.stderr)

    def test_gate_check_and_exact_dispatch(self):
        r = self.run_tool("gate.py", "check", "--help")
        self.assertEqual(r.returncode, 0)
        self.assertIn("whole-project gate for a Turbo Pascal", r.stdout + r.stderr)

        r = self.run_tool("gate.py", "exact", "--help")
        self.assertEqual(r.returncode, 0)
        self.assertIn("Rebuild full Turbo Pascal program", r.stdout + r.stderr)

        r = self.run_tool("gate.py", "game")
        self.assertIn("not a command for a linked image", r.stdout + r.stderr)

    def test_fingerprint_detects_tp_and_exepack(self):
        exe, _ovr, _map, _meta = synthetic_tp.make_synthetic_tp_program(append_fbov=True)
        exe_path = os.path.join(self.tmp, "SYNTH.EXE")
        with open(exe_path, "wb") as f:
            f.write(exe)
        r = subprocess.run(
            [sys.executable, os.path.join(EXHUME, "tools", "fingerprint.py"), exe_path],
            capture_output=True, text=True,
        )
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("Turbo Pascal overlays (FBOV): 1 overlaid unit(s)", r.stdout)
        self.assertIn("Turbo Pascal init chain: 2 consecutive far calls", r.stdout)
        self.assertIn("profile turbo-pascal", r.stdout)

        packed = synthetic_tp.pack_exepack(exe)
        packed_path = os.path.join(self.tmp, "PACKED.EXE")
        with open(packed_path, "wb") as f:
            f.write(packed)
        r2 = subprocess.run(
            [sys.executable, os.path.join(EXHUME, "tools", "fingerprint.py"), packed_path],
            capture_output=True, text=True,
        )
        self.assertEqual(r2.returncode, 0, r2.stderr)
        self.assertIn("packed by Microsoft EXEPACK", r2.stdout)


if __name__ == "__main__":
    unittest.main()
