"""Pure-Python 16-bit x86 (8086/80286) instruction decoder & operand classifier for Turbo Pascal.

Identifies exact instruction boundaries and operand byte spans (memory displacements,
immediates, near branches, far pointers, and segment/BP usage) with zero third-party
dependencies. When `iced-x86` is installed (e.g. inside Exhume's `.venv`), `format_insn`
uses it for full NASM disassembly; otherwise it falls back to a built-in mnemonic formatter.
"""
from __future__ import annotations

import struct
from dataclasses import dataclass

try:
    from iced_x86 import Decoder as _IcedDecoder, Formatter as _IcedFormatter, FormatterSyntax as _IcedSyntax
    _HAS_ICED = True
except ImportError:
    _HAS_ICED = False


SEG_PREFIXES = {0x26: "es", 0x2E: "cs", 0x36: "ss", 0x3E: "ds"}
OTHER_PREFIXES = {0xF0: "lock", 0xF2: "repne", 0xF3: "rep"}

# 1-byte opcodes taking no operands
_ONE_BYTE_NO_OP = {
    0x06, 0x07, 0x0E, 0x16, 0x17, 0x1E, 0x1F,
    0x27, 0x2F, 0x37, 0x3F,
    *range(0x40, 0x60),  # inc/dec/push/pop r16
    0x60, 0x61,          # pusha/popa (286)
    0x6C, 0x6D, 0x6E, 0x6F,  # insb/insw/outsb/outsw (286)
    *range(0x90, 0x9A),  # nop, xchg ax,r16, cbw, cwd
    0x9B, 0x9C, 0x9D, 0x9E, 0x9F,  # wait, pushf, popf, sahf, lahf
    0xA4, 0xA5, 0xA6, 0xA7, 0xAA, 0xAB, 0xAC, 0xAD, 0xAE, 0xAF,  # string ops
    0xC3, 0xC9, 0xCB, 0xCC, 0xCE, 0xCF,  # ret, leave, retf, int3, into, iret
    0xD6, 0xD7,          # salc, xlat
    0xEC, 0xED, 0xEE, 0xEF,  # in/out dx
    0xF4, 0xF5, 0xF8, 0xF9, 0xFA, 0xFB, 0xFC, 0xFD,  # hlt, cmc, flags
}

# Standard ModR/M opcodes without immediate
_MODRM_ONLY = {
    0x00, 0x01, 0x02, 0x03,
    0x08, 0x09, 0x0A, 0x0B,
    0x10, 0x11, 0x12, 0x13,
    0x18, 0x19, 0x1A, 0x1B,
    0x20, 0x21, 0x22, 0x23,
    0x28, 0x29, 0x2A, 0x2B,
    0x30, 0x31, 0x32, 0x33,
    0x38, 0x39, 0x3A, 0x3B,
    0x62, 0x63,  # bound, arpl
    0x84, 0x85, 0x86, 0x87, 0x88, 0x89, 0x8A, 0x8B, 0x8C, 0x8D, 0x8E, 0x8F,
    0xC4, 0xC5,  # les, lds
    0xD0, 0xD1, 0xD2, 0xD3,  # shifts by 1 / CL
    *range(0xD8, 0xE0),  # 8087 FPU
    0xFE, 0xFF,  # inc/dec/call/jmp/push r/m
}

# 1-byte opcodes with imm8
_IMM8_OPS = {
    0x04, 0x0C, 0x14, 0x1C, 0x24, 0x2C, 0x34, 0x3C,
    0x6A, 0xA8, *range(0xB0, 0xB8),
    0xD4, 0xD5,  # aam, aad
    0xE4, 0xE5, 0xE6, 0xE7,  # in/out imm8
}

# 1-byte opcodes with imm16
_IMM16_OPS = {
    0x05, 0x0D, 0x15, 0x1D, 0x25, 0x2D, 0x35, 0x3D,
    0x68, 0xA9, *range(0xB8, 0xC0),
    0xC2, 0xCA,  # ret/retf imm16
}


@dataclass(frozen=True)
class Insn:
    offset: int                 # offset within buffer
    raw: bytes                  # raw instruction bytes
    opcode: int                 # primary opcode byte (after prefixes)
    seg_override: str | None    # 'es'|'cs'|'ss'|'ds'|None
    disp_span: tuple[int, int] | None    # (pos_in_raw, size) for memory displacement / moffs16
    imm_span: tuple[int, int] | None     # (pos_in_raw, size) for immediate operand
    branch_span: tuple[int, int] | None  # (pos_in_raw, size) for relative branch/call disp
    far_span: tuple[int, int] | None     # (off_pos_in_raw, seg_pos_in_raw) for 9A / EA
    modrm: int | None           # ModR/M byte if present
    is_direct_mem: bool         # True for [disp16] (mod=0, rm=6) or moffs16 (A0..A3)
    uses_bp: bool               # True if ModR/M references BP ([bp+...])
    is_call_near: bool
    is_call_far: bool
    is_jmp_near: bool
    is_jmp_far: bool
    is_cond_jmp: bool
    is_ret: bool

    @property
    def length(self) -> int:
        return len(self.raw)

    @property
    def end(self) -> int:
        return self.offset + len(self.raw)

    def read_span_u16(self, span: tuple[int, int]) -> int:
        pos, sz = span
        if sz == 2:
            return struct.unpack_from("<H", self.raw, pos)[0]
        return self.raw[pos]

    def read_span_s16(self, span: tuple[int, int]) -> int:
        pos, sz = span
        if sz == 2:
            return struct.unpack_from("<h", self.raw, pos)[0]
        return struct.unpack_from("<b", self.raw, pos)[0]

    def near_target(self, base_offset: int = 0) -> int | None:
        if self.branch_span is None:
            return None
        rel = self.read_span_s16(self.branch_span)
        return (base_offset + self.end + rel) & 0xFFFF

    def far_target(self) -> tuple[int, int] | None:
        if self.far_span is None:
            return None
        opos, spos = self.far_span
        off = struct.unpack_from("<H", self.raw, opos)[0]
        seg = struct.unpack_from("<H", self.raw, spos)[0]
        return (seg, off)


def _decode_modrm(buf: bytes, pos: int) -> tuple[int, tuple[int, int] | None, bool, bool, int]:
    """Decode a 16-bit ModR/M byte at buf[pos].

    Returns (modrm, disp_span_in_buf, is_direct_mem, uses_bp, next_pos).
    """
    if pos >= len(buf):
        return 0, None, False, False, pos
    modrm = buf[pos]
    mod = (modrm >> 6) & 3
    rm = modrm & 7
    p = pos + 1
    disp_span = None
    is_direct = False
    uses_bp = False
    if mod == 0:
        if rm == 6:
            disp_span = (p, 2)
            is_direct = True
            p += 2
        elif rm in (2, 3):
            uses_bp = True
    elif mod == 1:
        disp_span = (p, 1)
        uses_bp = rm in (2, 3, 6)
        p += 1
    elif mod == 2:
        disp_span = (p, 2)
        uses_bp = rm in (2, 3, 6)
        p += 2
    return modrm, disp_span, is_direct, uses_bp, min(p, len(buf))


def decode_one(buf: bytes, offset: int = 0) -> Insn:
    """Decode one 16-bit x86 instruction at buf[offset]."""
    n = len(buf)
    p = offset
    seg_override = None
    while p < n and (buf[p] in SEG_PREFIXES or buf[p] in OTHER_PREFIXES):
        if buf[p] in SEG_PREFIXES:
            seg_override = SEG_PREFIXES[buf[p]]
        p += 1
    if p >= n:
        return Insn(offset, buf[offset:n], 0, seg_override, None, None, None, None, None,
                    False, False, False, False, False, False, False, False)

    op = buf[p]
    p += 1
    disp_span = None
    imm_span = None
    branch_span = None
    far_span = None
    modrm = None
    is_direct = False
    uses_bp = False
    is_call_near = False
    is_call_far = False
    is_jmp_near = False
    is_jmp_far = False
    is_cond_jmp = False
    is_ret = op in (0xC2, 0xC3, 0xCA, 0xCB, 0xCF)

    if op in _ONE_BYTE_NO_OP:
        pass
    elif op in _IMM8_OPS:
        imm_span = (p - offset, 1)
        p += 1
    elif op in _IMM16_OPS:
        imm_span = (p - offset, 2)
        p += 2
    elif op in (0xA0, 0xA1, 0xA2, 0xA3):  # mov al/ax, [moffs16] and reverse
        disp_span = (p - offset, 2)
        is_direct = True
        p += 2
    elif op == 0xC8:  # enter imm16, imm8
        imm_span = (p - offset, 2)
        p += 3
    elif op == 0xCD:  # int imm8 (or Borland 8087 emulator CD 34..3D)
        if p < n:
            vec = buf[p]
            p += 1
            if 0x34 <= vec <= 0x3B and p < n:
                # Borland 8087 emulator replaces 9B D8..DF modrm with CD 34..3B modrm
                modrm, dspan, is_direct, uses_bp, p = _decode_modrm(buf, p)
                if dspan is not None:
                    disp_span = (dspan[0] - offset, dspan[1])
            elif vec == 0x3C and p + 1 < n:
                # CD 3C <seg_op_byte> <modrm...>
                p += 1
                modrm, dspan, is_direct, uses_bp, p = _decode_modrm(buf, p)
                if dspan is not None:
                    disp_span = (dspan[0] - offset, dspan[1])
            else:
                imm_span = (p - 1 - offset, 1)
    elif 0x70 <= op <= 0x7F or 0xE0 <= op <= 0xE3:  # short jcc / loop / jcxz rel8
        branch_span = (p - offset, 1)
        is_cond_jmp = True
        p += 1
    elif op == 0xEB:  # jmp rel8
        branch_span = (p - offset, 1)
        is_jmp_near = True
        p += 1
    elif op == 0xE8:  # call rel16
        branch_span = (p - offset, 2)
        is_call_near = True
        p += 2
    elif op == 0xE9:  # jmp rel16
        branch_span = (p - offset, 2)
        is_jmp_near = True
        p += 2
    elif op == 0x9A:  # call far off16:seg16
        far_span = (p - offset, p + 2 - offset)
        is_call_far = True
        p += 4
    elif op == 0xEA:  # jmp far off16:seg16
        far_span = (p - offset, p + 2 - offset)
        is_jmp_far = True
        p += 4
    elif op == 0x0F and p < n:  # 2-byte escape (286/386)
        op2 = buf[p]
        p += 1
        if 0x80 <= op2 <= 0x8F:
            branch_span = (p - offset, 2)
            is_cond_jmp = True
            p += 2
        elif op2 in (0xAF, 0xB6, 0xB7, 0xBE, 0xBF, 0xA3, 0xAB, 0xB3, 0xBB, 0xBC, 0xBD):
            modrm, dspan, is_direct, uses_bp, p = _decode_modrm(buf, p)
            if dspan is not None:
                disp_span = (dspan[0] - offset, dspan[1])
        elif op2 in (0xA4, 0xAC, 0xBA):
            modrm, dspan, is_direct, uses_bp, p = _decode_modrm(buf, p)
            if dspan is not None:
                disp_span = (dspan[0] - offset, dspan[1])
            imm_span = (p - offset, 1)
            p += 1
    elif op in _MODRM_ONLY:
        modrm, dspan, is_direct, uses_bp, p = _decode_modrm(buf, p)
        if dspan is not None:
            disp_span = (dspan[0] - offset, dspan[1])
        if op == 0xFF and modrm is not None:
            reg = (modrm >> 3) & 7
            if reg == 2:
                is_call_near = True
            elif reg == 3:
                is_call_far = True
            elif reg == 4:
                is_jmp_near = True
            elif reg == 5:
                is_jmp_far = True
    elif op in (0x6B, 0x80, 0x82, 0x83, 0xC0, 0xC1, 0xC6):  # ModR/M + imm8
        modrm, dspan, is_direct, uses_bp, p = _decode_modrm(buf, p)
        if dspan is not None:
            disp_span = (dspan[0] - offset, dspan[1])
        imm_span = (p - offset, 1)
        p += 1
    elif op in (0x69, 0x81, 0xC7):  # ModR/M + imm16
        modrm, dspan, is_direct, uses_bp, p = _decode_modrm(buf, p)
        if dspan is not None:
            disp_span = (dspan[0] - offset, dspan[1])
        imm_span = (p - offset, 2)
        p += 2
    elif op == 0xF6:  # test/not/neg/mul/imul/div/idiv r/m8
        modrm, dspan, is_direct, uses_bp, p = _decode_modrm(buf, p)
        if dspan is not None:
            disp_span = (dspan[0] - offset, dspan[1])
        if modrm is not None and ((modrm >> 3) & 7) in (0, 1):
            imm_span = (p - offset, 1)
            p += 1
    elif op == 0xF7:  # test/not/neg/mul/imul/div/idiv r/m16
        modrm, dspan, is_direct, uses_bp, p = _decode_modrm(buf, p)
        if dspan is not None:
            disp_span = (dspan[0] - offset, dspan[1])
        if modrm is not None and ((modrm >> 3) & 7) in (0, 1):
            imm_span = (p - offset, 2)
            p += 2

    end = min(p, n)
    raw_len = end - offset
    if disp_span is not None and disp_span[0] + disp_span[1] > raw_len:
        disp_span = None
    if imm_span is not None and imm_span[0] + imm_span[1] > raw_len:
        imm_span = None
    if branch_span is not None and branch_span[0] + branch_span[1] > raw_len:
        branch_span = None
    if far_span is not None and far_span[1] + 2 > raw_len:
        far_span = None
    return Insn(
        offset=offset,
        raw=buf[offset:end],
        opcode=op,
        seg_override=seg_override,
        disp_span=disp_span,
        imm_span=imm_span,
        branch_span=branch_span,
        far_span=far_span,
        modrm=modrm,
        is_direct_mem=is_direct,
        uses_bp=uses_bp,
        is_call_near=is_call_near,
        is_call_far=is_call_far,
        is_jmp_near=is_jmp_near,
        is_jmp_far=is_jmp_far,
        is_cond_jmp=is_cond_jmp,
        is_ret=is_ret,
    )


def decode_all(buf: bytes, start: int = 0, end: int | None = None) -> list[Insn]:
    """Decode all 16-bit x86 instructions in buf[start:end]."""
    stop = len(buf) if end is None else min(end, len(buf))
    out: list[Insn] = []
    p = start
    while p < stop:
        ins = decode_one(buf, p)
        if ins.length == 0:
            break
        out.append(ins)
        p += ins.length
    return out


_REG16 = ("ax", "cx", "dx", "bx", "sp", "bp", "si", "di")
_REG8 = ("al", "cl", "dl", "bl", "ah", "ch", "dh", "bh")
_JCC = (
    "jo", "jno", "jb", "jae", "je", "jne", "jbe", "ja",
    "js", "jns", "jp", "jnp", "jl", "jge", "jle", "jg",
)


def format_insn(ins: Insn, base_offset: int = 0) -> str:
    """Format one 16-bit instruction as readable assembly (uses iced-x86 when installed)."""
    if _HAS_ICED:
        dec = _IcedDecoder(16, ins.raw, ip=base_offset + ins.offset)
        i = dec.decode()
        fmt = _IcedFormatter(_IcedSyntax.NASM)
        return fmt.format(i)
    # Clean pure-Python fallback formatter for common Turbo Pascal instructions
    op = ins.opcode
    if op == 0x55:
        return "push bp"
    if op == 0x5D:
        return "pop bp"
    if op == 0x89 and ins.modrm == 0xE5 or (op == 0x8B and ins.modrm == 0xEC):
        return "mov bp, sp"
    if op == 0x89 and ins.modrm == 0xEC or (op == 0x8B and ins.modrm == 0xE5):
        return "mov sp, bp"
    if op == 0x90:
        return "nop"
    if op == 0xC3:
        return "ret"
    if op == 0xCB:
        return "retf"
    if op == 0xC2 and ins.imm_span:
        return f"ret {ins.read_span_u16(ins.imm_span):#x}"
    if op == 0xCA and ins.imm_span:
        return f"retf {ins.read_span_u16(ins.imm_span):#x}"
    if op == 0xE8 and ins.branch_span:
        return f"call {ins.near_target(base_offset):04x}h"
    if op == 0xE9 and ins.branch_span:
        return f"jmp {ins.near_target(base_offset):04x}h"
    if op == 0xEB and ins.branch_span:
        return f"jmp short {ins.near_target(base_offset):04x}h"
    if 0x70 <= op <= 0x7F and ins.branch_span:
        return f"{_JCC[op - 0x70]} {ins.near_target(base_offset):04x}h"
    if op == 0x9A and ins.far_span:
        seg, off = ins.far_target()
        return f"call far {seg:04x}h:{off:04x}h"
    if op == 0xEA and ins.far_span:
        seg, off = ins.far_target()
        return f"jmp far {seg:04x}h:{off:04x}h"
    if 0xB8 <= op <= 0xBF and ins.imm_span:
        return f"mov {_REG16[op - 0xB8]}, {ins.read_span_u16(ins.imm_span):#x}"
    if 0xB0 <= op <= 0xB7 and ins.imm_span:
        return f"mov {_REG8[op - 0xB0]}, {ins.read_span_u16(ins.imm_span):#x}"
    if 0x50 <= op <= 0x57:
        return f"push {_REG16[op - 0x50]}"
    if 0x58 <= op <= 0x5F:
        return f"pop {_REG16[op - 0x58]}"
    if op == 0x0E:
        return "push cs"
    if op == 0xA1 and ins.disp_span:
        return f"mov ax, [{ins.read_span_u16(ins.disp_span):#06x}]"
    if op == 0xA3 and ins.disp_span:
        return f"mov [{ins.read_span_u16(ins.disp_span):#06x}], ax"
    if op == 0xA0 and ins.disp_span:
        return f"mov al, [{ins.read_span_u16(ins.disp_span):#06x}]"
    if op == 0xA2 and ins.disp_span:
        return f"mov [{ins.read_span_u16(ins.disp_span):#06x}], al"
    if op == 0xCD and len(ins.raw) >= 2:
        return f"int {ins.raw[1]:#04x}"
    return "db " + ", ".join(f"{b:02x}h" for b in ins.raw)


def disassemble_lines(buf: bytes, base_offset: int = 0) -> list[tuple[int, bytes, str]]:
    """Return [(offset, raw_bytes, text), ...] for buf."""
    return [(base_offset + ins.offset, ins.raw, format_insn(ins, base_offset)) for ins in decode_all(buf)]
