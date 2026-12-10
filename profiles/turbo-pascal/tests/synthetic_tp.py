"""Pure-Python synthetic Turbo Pascal DOS binary, EXEPACK, FBOV, and .MAP builders for tests.

Never uses or ships any proprietary Borland binaries or DOS executables.
"""
from __future__ import annotations

import os
import struct
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.normpath(os.path.join(HERE, "..", "tools"))
if TOOLS not in sys.path:
    sys.path.insert(0, TOOLS)

import tpimage


def pad16(b: bytes) -> bytes:
    rem = len(b) % 16
    return b if rem == 0 else b + bytes(16 - rem)


def make_stub_segment(file_off: int, code_size: int, fixup_size: int, entry_offsets: list[int],
                      link: int = 0) -> bytes:
    """Build a valid paragraph-aligned Turbo Pascal INT 3Fh overlay stub segment."""
    buf = bytearray(0x20 + len(entry_offsets) * 5)
    buf[0:2] = b"\xcd\x3f"
    struct.pack_into("<IHHHH", buf, 4, file_off, code_size, fixup_size, len(entry_offsets), link)
    for i, coff in enumerate(entry_offsets):
        q = 0x20 + i * 5
        buf[q:q + 2] = b"\xcd\x3f"
        struct.pack_into("<H", buf, q + 2, coff)
        buf[q + 4] = 0
    return pad16(bytes(buf))


def pack_exepack(unpacked_mz: bytes) -> bytes:
    """Build a valid Microsoft EXEPACK-compressed MZ executable from an unpacked MZ."""
    mz = tpimage.MZImage.parse(unpacked_mz)
    img = pad16(mz.image)
    dest_len = len(img) // 16

    # Encode compressed payload: keep first 16 bytes verbatim, RLE-encode any trailing zeros, copy middle.
    prefix_len = min(16, len(img))
    tail = img[prefix_len:]
    stream = bytearray(img[:prefix_len])
    if tail:
        # Check if tail has a trailing zero run >= 8 bytes to exercise both 0xB0 fill and 0xB2 copy.
        nz = len(tail)
        while nz > 0 and tail[nz - 1] == 0:
            nz -= 1
        zero_run = len(tail) - nz
        if zero_run >= 8 and nz > 0:
            # First decoded (at end of stream): fill zeros (cmd 0xB0)
            # Second decoded (last command, earlier in stream): copy literal bytes (cmd 0xB3 = 0xB2 | 0x01)
            stream.extend(tail[:nz])
            stream.extend(struct.pack("<H", nz))
            stream.append(0xB3)
            stream.append(0x00)
            stream.extend(struct.pack("<H", zero_run))
            stream.append(0xB0)
        else:
            stream.extend(tail)
            stream.extend(struct.pack("<H", len(tail)))
            stream.append(0xB3)

    # Pad packed stream to paragraph boundary with 0xFF (EXEPACK standard)
    rem = len(stream) % 16
    if rem:
        stream.extend(b"\xff" * (16 - rem))
    cs = len(stream) // 16

    # Build EXEPACK stub (16-byte header + tiny stub + "Packed file is corrupt" + 16-section reloc table)
    sections: list[list[int]] = [[] for _ in range(16)]
    for off, seg in mz.reloc_entries:
        lin = seg * 16 + off
        sec = lin // 0x10000
        sections[sec].append(lin % 0x10000)

    rel_tbl = bytearray()
    for sec_offs in sections:
        rel_tbl.extend(struct.pack("<H", len(sec_offs)))
        for o in sec_offs:
            rel_tbl.extend(struct.pack("<H", o))

    stub_body = b"\x90\x90" + b"Packed file is corrupt" + bytes(rel_tbl)
    exepack_size = 16 + len(stub_body)
    stub_hdr = struct.pack(
        "<7H2s",
        mz.ip,
        mz.cs,
        0,
        exepack_size,
        mz.sp,
        mz.ss,
        dest_len,
        b"RB",
    )
    packed_img = bytes(stream) + stub_hdr + stub_body
    return tpimage.MZImage.build_mz(
        packed_img,
        [],
        cs=cs,
        ip=16,
        ss=mz.ss,
        sp=mz.sp,
        min_alloc=mz.min_alloc,
        max_alloc=mz.max_alloc,
        trailing=mz.trailing,
    )


def make_synthetic_tp_program(
    *,
    append_fbov: bool = False,
    data_shift: int = 0,
    code_shift: int = 0,
    mutate_const: bool = False,
    wrong_global: bool = False,
    mutate_pool: bool = False,
) -> tuple[bytes, bytes | None, str, dict]:
    """Construct a complete, realistic synthetic Turbo Pascal MZ + FBOV binary and matching .MAP.

    Layout (all paragraph-aligned):
      - MAIN  (CODE): init chain calling SYSTEM:0000, RES00:init, then retf
      - RES00 (CODE):
          * optional padding proc (when code_shift > 0)
          * pre-entry literal pool ("HI", Pascal string: 02 48 49) + nested proc (push bp; mov bp,sp; inc ax; pop bp; ret)
          * AddScore: reads DGROUP gScore, adds const 5 (or 6 if mutate_const), calls nested proc,
                      loads literal pool offset, calls OVL00.DoWork far, stores back to gScore, retf
          * Helper: near helper called by AddScore or standalone
          * res00_init: retf
      - OVL00 (stub segment in resident EXE, code in FBOV overlay):
          * DoWork: push bp; mov bp,sp; mov ax,[gCount]; inc ax; mov [gCount],ax; pop bp; retf
      - SYSTEM (CODE): `mov ax, DGROUP; mov ds, ax; retf` (with MZ relocation on DGROUP word!)
      - DATA  (DGROUP): zero-initialized + Borland copyright string + gScore + gCount

    Returns (exe_bytes, ovr_bytes_or_None, map_text, meta_dict).
    """
    # DGROUP layout (shifts by data_shift in Pass B!)
    g_score_off = 0x0040 + data_shift
    g_count_off = 0x0042 + data_shift
    use_score_off = (g_score_off + 2) if wrong_global else g_score_off
    const_val = 6 if mutate_const else 5

    # Overlay OVL00 code:
    #   push bp (55); mov bp,sp (8B EC); mov ax,[gCount] (A1 xx xx); inc ax (40);
    #   mov [gCount],ax (A3 xx xx); pop bp (5D); retf (CB)
    ovl_code = bytearray()
    ovl_code += b"\x55\x8b\xec"
    ovl_code += b"\xa1" + struct.pack("<H", g_count_off)
    ovl_code += b"\x40"
    ovl_code += b"\xa3" + struct.pack("<H", g_count_off)
    ovl_code += b"\x5d\xcb"
    ovl_fixups: list[int] = []
    ovl_entries = [0x0000]
    fbov = tpimage.build_fbov([(bytes(ovl_code), ovl_fixups)])

    # Calculate segment paragraphs in resident load module:
    # MAIN: para 0x0000, size 0x0020 (2 paras)
    # RES00: para 0x0002, size computed dynamically
    # OVL00 stub: right after RES00
    # SYSTEM: right after OVL00 stub
    # DATA (DGROUP): right after SYSTEM

    # Build RES00 code first (we need stub_seg for the far call, so build in two passes or reserve)
    pad_proc_bytes = (b"\x90" * code_shift) if code_shift else b""
    lit_pool = b"\x02HI" if not mutate_pool else b"\x02BY"
    nested_code = b"\x55\x8b\xec\x40\x5d\xc3"  # 6 bytes

    lit_off = len(pad_proc_bytes)
    nested_off = lit_off + len(lit_pool)
    addscore_off = nested_off + len(nested_code)

    # First calculate RES00 length to determine OVL00 stub paragraph
    # AddScore instructions:
    #   +00: 55 8B EC                     push bp; mov bp,sp
    #   +03: A1 <use_score_off>           mov ax, [gScore]
    #   +06: 05 <const_val>               add ax, 5
    #   +09: 55 0E E8 <rel16 to nested>   push bp; push cs; call nested
    #   +0E: B8 <lit_off>                 mov ax, offset lit_pool
    #   +11: 9A 20 00 <stub_seg>          call far OVL00_stub:0020
    #   +16: E8 <rel16 to Helper>         call Helper
    #   +19: A3 <use_score_off>           mov [gScore], ax
    #   +1C: 5D CB                        pop bp; retf
    # Total AddScore = 0x1E (30 bytes)
    helper_off = addscore_off + 0x1E
    helper_code = b"\x55\x8b\xec\x40\x5d\xc3"  # 6 bytes
    res00_init_off = helper_off + len(helper_code)
    res00_init_code = b"\xcb"  # 1 byte
    res00_total_padded = len(pad16(bytes(res00_init_off + len(res00_init_code))))

    main_para = 0x0000
    main_paras = 1
    res00_para = main_para + main_paras
    res00_paras = res00_total_padded // 16
    ovl_stub_para = res00_para + res00_paras

    stub_bytes = make_stub_segment(8, len(ovl_code), len(ovl_fixups) * 2, ovl_entries)
    ovl_stub_paras = len(stub_bytes) // 16
    sys_para = ovl_stub_para + ovl_stub_paras
    sys_paras = 2
    dgroup_para = sys_para + sys_paras

    # Now assemble exact RES00 bytes
    res00 = bytearray()
    res00 += pad_proc_bytes
    res00 += lit_pool
    res00 += nested_code
    assert len(res00) == addscore_off
    res00 += b"\x55\x8b\xec"
    res00 += b"\xa1" + struct.pack("<H", use_score_off)
    res00 += b"\x05" + struct.pack("<H", const_val)
    # push bp; push cs; call near nested_off
    res00 += b"\x55\x0e\xe8"
    call_next_1 = len(res00) + 2
    res00 += struct.pack("<h", nested_off - call_next_1)
    # mov ax, lit_off
    res00 += b"\xb8" + struct.pack("<H", lit_off)
    # call far ovl_stub_para:0020
    res00 += b"\x9a" + struct.pack("<HH", 0x0020, ovl_stub_para)
    far_reloc_in_res00 = len(res00) - 2
    # call near helper_off
    res00 += b"\xe8"
    call_next_2 = len(res00) + 2
    res00 += struct.pack("<h", helper_off - call_next_2)
    # mov [gScore], ax; pop bp; retf
    res00 += b"\xa3" + struct.pack("<H", use_score_off)
    res00 += b"\x5d\xcb"
    assert len(res00) == helper_off
    res00 += helper_code
    assert len(res00) == res00_init_off
    res00 += res00_init_code
    res00_padded = pad16(bytes(res00))

    # MAIN: init chain calling SYSTEM:0000, RES00:res00_init_off, then CB
    main_code = bytearray()
    main_code += b"\x9a" + struct.pack("<HH", 0x0000, sys_para)
    main_code += b"\x9a" + struct.pack("<HH", res00_init_off, res00_para)
    main_code += b"\xcb"
    main_padded = pad16(bytes(main_code))
    assert len(main_padded) == main_paras * 16

    # SYSTEM: mov ax, dgroup_para; mov ds, ax; retf + runtime string
    sys_code = bytearray()
    sys_code += b"\xb8" + struct.pack("<H", dgroup_para) + b"\x8e\xd8\xcb"
    sys_padded = pad16(bytes(sys_code) + b"Runtime error ")
    assert len(sys_padded) == sys_paras * 16

    # DATA (DGROUP)
    data_buf = bytearray(0x0100 + data_shift)
    sig = b"Portions Copyright (c) 1983,90 Borland"
    data_buf[0:len(sig)] = sig

    load_image = main_padded + res00_padded + stub_bytes + sys_padded + bytes(data_buf)
    relocs = [
        (3, main_para),                    # SYSTEM seg in init chain
        (8, main_para),                    # RES00 seg in init chain
        (far_reloc_in_res00, res00_para),  # OVL00 stub seg in AddScore far call
        (1, sys_para),                     # DGROUP seg in SYSTEM init
    ]
    exe = tpimage.MZImage.build_mz(
        load_image,
        relocs,
        cs=main_para,
        ip=0,
        ss=dgroup_para,
        sp=0x1000,
        trailing=fbov if append_fbov else b"",
    )

    # Matching Borland .MAP file
    map_lines = [
        " Start  Stop   Length Name                   Class",
        "",
        f" {main_para * 16:05X}H {main_para * 16 + len(main_padded) - 1:05X}H {len(main_padded):05X}H MAIN                   CODE",
        f" {res00_para * 16:05X}H {res00_para * 16 + len(res00_padded) - 1:05X}H {len(res00_padded):05X}H RES00                  CODE",
        f" {ovl_stub_para * 16:05X}H {ovl_stub_para * 16 + len(stub_bytes) - 1:05X}H {len(stub_bytes):05X}H OVL00                  CODE",
        f" {sys_para * 16:05X}H {sys_para * 16 + len(sys_padded) - 1:05X}H {len(sys_padded):05X}H SYSTEM                 CODE",
        f" {dgroup_para * 16:05X}H {dgroup_para * 16 + len(data_buf) - 1:05X}H {len(data_buf):05X}H DATA                   DATA",
        "",
        "  Address         Publics by Value",
        "",
    ]
    if code_shift:
        map_lines.append(f" {res00_para:04X}:0000       RES00.__EXHUME_PAD_CODE")
    map_lines += [
        f" {res00_para:04X}:{addscore_off:04X}       RES00.ADDSCORE",
        f" {res00_para:04X}:{helper_off:04X}       RES00.HELPER",
        f" {ovl_stub_para:04X}:0020       OVL00.DOWORK",
        f" {dgroup_para:04X}:{g_score_off:04X}       GLOBALS.GSCORE",
        f" {dgroup_para:04X}:{g_count_off:04X}       GLOBALS.GCOUNT",
        "",
        f"Program entry point at {main_para:04X}:0000",
        "",
    ]
    meta = {
        "main_para": main_para,
        "res00_para": res00_para,
        "res00_size": len(res00_padded),
        "ovl_stub_para": ovl_stub_para,
        "ovl_size": len(ovl_code),
        "sys_para": sys_para,
        "sys_size": len(sys_padded),
        "dgroup_para": dgroup_para,
        "addscore_off": addscore_off,
        "addscore_size": 0x1E,
        "helper_off": helper_off,
        "helper_size": len(helper_code),
        "res00_init_off": res00_init_off,
        "g_score_off": g_score_off,
        "g_count_off": g_count_off,
    }
    return exe, (None if append_fbov else fbov), "\n".join(map_lines), meta
