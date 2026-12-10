"""Unit tests for tpmap.py: Borland .MAP parsing, TOML registries, bootstrapping, and skeletons."""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
import unittest

TESTS = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.normpath(os.path.join(TESTS, "..", "tools"))
for p in (TESTS, TOOLS):
    if p not in sys.path:
        sys.path.insert(0, p)

import synthetic_tp
import tpmap


class TPMapTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="exhume-tp-map-")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_parse_map_with_lines(self):
        _exe, _ovr, map_text, meta = synthetic_tp.make_synthetic_tp_program()
        map_text += (
            "\nLine numbers for RES00(RES00.PAS) segment RES00\n"
            f"   12 {meta['res00_para']:04X}:{meta['addscore_off']:04X}    15 {meta['res00_para']:04X}:{meta['helper_off']:04X}\n"
        )
        mf = tpmap.MapFile.parse(map_text)
        self.assertEqual(len(mf.code_segments()), 4)
        self.assertIsNotNone(mf.data_segment())
        self.assertEqual(mf.data_segment().para, meta["dgroup_para"])
        self.assertEqual(mf.entry, (meta["main_para"], 0))
        pub, delta = mf.resolve_data(meta["g_score_off"] + 1)
        self.assertIsNotNone(pub)
        self.assertEqual(pub.name, "GLOBALS.GSCORE")
        self.assertEqual(delta, 1)
        self.assertEqual(len(mf.lines), 2)
        self.assertEqual(mf.lines[0].line, 12)

    def test_bootstrap_and_registry_roundtrip_and_skeleton(self):
        exe, ovr, _map, meta = synthetic_tp.make_synthetic_tp_program(append_fbov=False)
        units, symbols, dseg = tpmap.bootstrap_registries(exe, ovr, program_name="MAIN")
        ids = {u.id for u in units}
        self.assertIn("MAIN", ids)
        self.assertIn("RES00", ids)
        self.assertIn("OVL00", ids)
        self.assertIn("SYSTEM", ids)

        u_path = os.path.join(self.tmp, "units.toml")
        s_path = os.path.join(self.tmp, "symbols.toml")
        d_path = os.path.join(self.tmp, "dseg.toml")
        dseg.append(tpmap.DSegEntry(offset=meta["g_score_off"], name="gScore", pascal_type="Word", size=2))

        tpmap.save_units(u_path, units)
        tpmap.save_symbols(s_path, symbols)
        tpmap.save_dseg(d_path, dseg)

        units2 = tpmap.load_units(u_path)
        symbols2 = tpmap.load_symbols(s_path)
        dseg2 = tpmap.load_dseg(d_path)
        self.assertEqual([(u.id, u.kind, u.segment) for u in units], [(u.id, u.kind, u.segment) for u in units2])
        self.assertEqual(len(symbols), len(symbols2))
        self.assertEqual(dseg2[0].name, "gScore")

        ovl_u = next(u for u in units2 if u.id == "OVL00")
        sk = tpmap.generate_unit_skeleton(ovl_u, symbols2, uses=["GLOBALS"])
        self.assertIn("{$O+,F+}", sk)
        self.assertIn("unit OVL00;", sk)
        self.assertIn("{@stub} procedure ovl00_fn_0000;", sk)


if __name__ == "__main__":
    unittest.main()
