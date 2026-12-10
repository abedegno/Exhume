"""Unit tests for tpimage.py: MZ parsing, EXEPACK unpacking, FBOV overlays, init chain."""
from __future__ import annotations

import os
import sys
import unittest

TESTS = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.normpath(os.path.join(TESTS, "..", "tools"))
for p in (TESTS, TOOLS):
    if p not in sys.path:
        sys.path.insert(0, p)

import synthetic_tp
import tpimage


class TPImageTest(unittest.TestCase):
    def test_mz_and_init_chain_and_dgroup(self):
        exe, ovr, _map, meta = synthetic_tp.make_synthetic_tp_program(append_fbov=False)
        mz = tpimage.MZImage.parse(exe)
        self.assertEqual(mz.cs, meta["main_para"])
        self.assertEqual(mz.ip, 0)
        calls = tpimage.init_chain(mz)
        self.assertEqual(len(calls), 2)
        self.assertEqual((calls[0].segment, calls[0].offset), (meta["sys_para"], 0))
        self.assertEqual((calls[1].segment, calls[1].offset), (meta["res00_para"], meta["res00_init_off"]))
        self.assertEqual(tpimage.guess_dgroup_para(mz, calls), meta["dgroup_para"])

        info = tpimage.inspect_tp(exe, ovr)
        self.assertEqual(info["overlay_mode"], "separate")
        self.assertEqual(info["overlay_count"], 1)
        self.assertEqual(info["overlay_errors"], [])
        self.assertEqual(info["dgroup_para_guess"], meta["dgroup_para"])

    def test_dgroup_guess_tp7_mov_dx_ds(self):
        exe, _ovr, _map, meta = synthetic_tp.make_synthetic_tp_program(append_fbov=False)
        # Patch SYSTEM init from `B8 xx xx 8E D8` (mov ax, imm16; mov ds, ax)
        # to TP 6.0/7.0's `BA xx xx 8E DA` (mov dx, imm16; mov ds, dx).
        mz = tpimage.MZImage.parse(exe)
        sys_off = meta["sys_para"] * 16
        img = bytearray(mz.image)
        img[sys_off] = 0xBA
        img[sys_off + 4] = 0xDA
        exe_tp7 = tpimage.MZImage.build_mz(
            bytes(img), mz.reloc_entries, cs=mz.cs, ip=mz.ip, ss=mz.ss, sp=mz.sp
        )
        mz7 = tpimage.MZImage.parse(exe_tp7)
        calls7 = tpimage.init_chain(mz7)
        self.assertEqual(tpimage.guess_dgroup_para(mz7, calls7), meta["dgroup_para"])

    def test_appended_fbov_and_corrupt_rejection(self):
        exe, ovr, _map, _meta = synthetic_tp.make_synthetic_tp_program(append_fbov=True)
        self.assertIsNone(ovr)
        self.assertTrue(tpimage.is_tp_fbov(exe))
        ovls, errs = tpimage.parse_fbov(exe)
        self.assertEqual(errs, [])
        self.assertEqual(len(ovls), 1)
        self.assertEqual(ovls[0].entry_count, 1)
        self.assertEqual(ovls[0].entries[0].stub_offset, 0x20)
        self.assertEqual(ovls[0].entries[0].code_offset, 0x00)

        # Corrupt FBOV length field -> must fail validation
        bad = bytearray(exe)
        bad[-1] ^= 0xFF
        _ovls2, errs2 = tpimage.parse_fbov(exe[:-2])
        self.assertTrue(len(errs2) > 0)

    def test_exepack_roundtrip(self):
        exe, _ovr, _map, _meta = synthetic_tp.make_synthetic_tp_program(append_fbov=False)
        self.assertFalse(tpimage.is_exepack(exe))
        packed = synthetic_tp.pack_exepack(exe)
        self.assertTrue(tpimage.is_exepack(packed))

        unpacked = tpimage.unexepack(packed)
        self.assertFalse(tpimage.is_exepack(unpacked))
        mz_orig = tpimage.MZImage.parse(exe)
        mz_unp = tpimage.MZImage.parse(unpacked)
        self.assertEqual(mz_unp.image[:len(mz_orig.image)], mz_orig.image)
        self.assertEqual((mz_unp.cs, mz_unp.ip), (mz_orig.cs, mz_orig.ip))
        self.assertEqual(set(mz_unp.relocs.keys()), set(mz_orig.relocs.keys()))

    def test_invalid_mz_raises(self):
        with self.assertRaises(tpimage.ImageError):
            tpimage.MZImage.parse(b"NOT_AN_MZ_FILE")


if __name__ == "__main__":
    unittest.main()
