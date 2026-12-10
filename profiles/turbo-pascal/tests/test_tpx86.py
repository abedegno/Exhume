"""Unit tests for tpx86.py: 16-bit 8086/286 instruction lengths and operand spans."""
from __future__ import annotations

import os
import struct
import sys
import unittest

TOOLS = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tools"))
if TOOLS not in sys.path:
    sys.path.insert(0, TOOLS)

import tpx86


class TPX86Test(unittest.TestCase):
    def test_standard_prologue_and_direct_ds(self):
        # push bp; mov bp,sp; mov ax,[0040h]; add ax,5; mov [bp-2],ax; mov [0040h],ax; pop bp; retf 4
        code = (
            b"\x55"
            b"\x8b\xec"
            b"\xa1\x40\x00"
            b"\x05\x05\x00"
            b"\x89\x46\xfe"
            b"\xa3\x40\x00"
            b"\x5d"
            b"\xca\x04\x00"
        )
        insns = tpx86.decode_all(code)
        self.assertEqual([i.length for i in insns], [1, 2, 3, 3, 3, 3, 1, 3])
        # mov ax,[0040h]
        self.assertTrue(insns[2].is_direct_mem)
        self.assertFalse(insns[2].uses_bp)
        self.assertEqual(insns[2].read_span_u16(insns[2].disp_span), 0x0040)
        # add ax, 5
        self.assertEqual(insns[3].read_span_u16(insns[3].imm_span), 5)
        # mov [bp-2], ax -> uses BP, not direct DS
        self.assertTrue(insns[4].uses_bp)
        self.assertFalse(insns[4].is_direct_mem)
        # retf 4
        self.assertTrue(insns[7].is_ret)
        self.assertEqual(insns[7].read_span_u16(insns[7].imm_span), 4)

    def test_branches_calls_and_286_and_fpu_emulator(self):
        # enter 8,0; push 1234h; call near +10; call far 1234:5678; CD 35 1E 50 00 (emulated fpu [0050h]); leave; retf
        code = (
            b"\xc8\x08\x00\x00"
            b"\x68\x34\x12"
            b"\xe8\x0a\x00"
            b"\x9a\x78\x56\x34\x12"
            b"\xcd\x35\x1e\x50\x00"
            b"\xc9"
            b"\xcb"
        )
        insns = tpx86.decode_all(code)
        self.assertEqual([i.length for i in insns], [4, 3, 3, 5, 5, 1, 1])
        self.assertEqual(insns[1].read_span_u16(insns[1].imm_span), 0x1234)
        self.assertTrue(insns[2].is_call_near)
        self.assertEqual(insns[2].near_target(0x0100), 0x0100 + 10 + 10)
        self.assertTrue(insns[3].is_call_far)
        self.assertEqual(insns[3].far_target(), (0x1234, 0x5678))
        self.assertTrue(insns[4].is_direct_mem)
        self.assertEqual(insns[4].read_span_u16(insns[4].disp_span), 0x0050)
        self.assertTrue(insns[6].is_ret)


if __name__ == "__main__":
    unittest.main()
