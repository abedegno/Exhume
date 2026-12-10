"""Tests for tpmerge.py, tpgate.py (including caching & --fail-test), and tprebuild.py."""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tempfile
import unittest

EXHUME = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
TESTS = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.normpath(os.path.join(TESTS, "..", "tools"))
for p in (TESTS, TOOLS, os.path.join(EXHUME, "tools")):
    if p not in sys.path:
        sys.path.insert(0, p)

import test_tpmatch
import tpgate
import tpmap
import tpmatch
import tpmerge
import tprebuild
import tptc


class TPGateMergeRebuildTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="exhume-tp-gate-")
        self.cfg, self.s, self.meta = test_tpmatch.make_synthetic_project(self.tmp)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_merge_accepts_unit_and_updates_l2_and_refuses_stubs(self):
        ctx = tpmatch.load_target_context(self.s)
        tc = tptc.Toolchain(self.s, runner=test_tpmatch.make_fake_tpc_runner())

        ok, _res, msg = tpmerge.merge_unit(tc, ctx, ctx.unit_by_id["RES00"])
        self.assertTrue(ok, msg)
        self.assertIn("ACCEPTED RES00", msg)
        with open(self.s.matched, encoding="utf-8") as f:
            self.assertIn("RES00", f.read())

        syms = tpmap.load_symbols(self.s.symbols_file)
        res00_levels = {s.name: s.level for s in syms if s.unit == "RES00"}
        self.assertEqual(res00_levels, {"AddScore": "L2", "Helper": "L2"})

        with open(os.path.join(self.s.build, "tp", "accepted.json"), encoding="utf-8") as f:
            acc = json.load(f)
        self.assertEqual(acc["RES00"]["routines_matched"], 2)

        # Mark Helper as {@stub} -> merge must refuse without --allow-stubs
        p = os.path.join(self.s.src, "RES00.PAS")
        with open(p, encoding="utf-8") as f:
            old_text = f.read()
        with open(p, "w", encoding="utf-8") as f:
            f.write(old_text.replace("procedure Helper;\nbegin", "{@stub} procedure Helper;\nbegin"))
        ok2, _res2, msg2 = tpmerge.merge_unit(tc, ctx, ctx.unit_by_id["RES00"], allow_stubs=False)
        self.assertFalse(ok2)
        self.assertIn("{@stub}", msg2)

    def test_gate_passes_caches_and_fail_test_catches_mutation(self):
        tc = tptc.Toolchain(self.s, runner=test_tpmatch.make_fake_tpc_runner())
        args = argparse.Namespace(
            all=True, fast=False, no_build=False, units=None,
            include_wip=False, fail_test=True, exact=True, verbose=True,
        )
        rc = tpgate.run_gate(tc, self.s, args)
        self.assertEqual(rc, 0)

        # Second run without --all should hit cache and still succeed
        args_cached = argparse.Namespace(
            all=False, fast=True, no_build=False, units=None,
            include_wip=False, fail_test=False, exact=False, verbose=False,
        )
        rc2 = tpgate.run_gate(tc, self.s, args_cached)
        self.assertEqual(rc2, 0)

    def test_rebuild_exact_and_detects_single_byte_diff(self):
        tc_ok = tptc.Toolchain(self.s, runner=test_tpmatch.make_fake_tpc_runner())
        rep = tprebuild.rebuild_and_verify(tc_ok, self.s)
        self.assertTrue(rep.ok, (rep.notes, rep.exe_diffs, rep.ovr_diffs))

        tc_bad = tptc.Toolchain(self.s, runner=test_tpmatch.make_fake_tpc_runner(mutate_const=True))
        rep_bad = tprebuild.rebuild_and_verify(tc_bad, self.s)
        self.assertFalse(rep_bad.ok)
        self.assertEqual(len(rep_bad.exe_diffs), 1)

        # Declare exact known_diff -> now passes!
        off, ob, bb = rep_bad.exe_diffs[0]
        self.s.known_diffs = {off: (ob, bb)}
        rep_known = tprebuild.rebuild_and_verify(tc_bad, self.s)
        self.assertTrue(rep_known.ok, rep_known.notes)


if __name__ == "__main__":
    unittest.main()
