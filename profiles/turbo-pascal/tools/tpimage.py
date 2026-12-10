"""DOS MZ, Microsoft EXEPACK, and Borland Turbo Pascal FBOV overlay image tools.

Pure-Python (standard library only) inspection, unpacking, and overlay extraction for
16-bit DOS programs compiled with Turbo Pascal 4.0-7.0 / Borland Pascal 7.0.

Usage:
    python3 profiles/turbo-pascal/tools/tpimage.py inspect EXE [OVR]
    python3 profiles/turbo-pascal/tools/tpimage.py unpack PACKED.EXE OUT.EXE
    python3 profiles/turbo-pascal/tools/tpimage.py overlays EXE [OVR] [--extract DIR] [--json OUT]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import struct
import sys
from dataclasses import dataclass, field


class ImageError(ValueError):
    """Raised when an executable, EXEPACK stream, or FBOV overlay is malformed."""


@dataclass
class MZImage:
    raw: bytes
    header_size: int
    load_end: int
    image: bytes
    relocs: dict[int, int]  # load-module offset -> relocated segment word value
    reloc_entries: list[tuple[int, int]]  # (offset, segment) as stored in header
    min_alloc: int
    max_alloc: int
    ss: int
    sp: int
    ip: int
    cs: int
    checksum: int
    reloc_table_off: int
    overlay_num: int

    @classmethod
    def parse(cls, data: bytes) -> "MZImage":
        if len(data) < 0x1C or data[:2] not in (b"MZ", b"ZM"):
            raise ImageError("not a DOS MZ executable")
        fields = struct.unpack_from("<14H", data, 0)
        cblp, cp, crlc, cparhdr = fields[1], fields[2], fields[3], fields[4]
        min_alloc, max_alloc, ss, sp = fields[5], fields[6], fields[7], fields[8]
        checksum, ip, cs, lfarlc, ovno = fields[9], fields[10], fields[11], fields[12], fields[13]

        hdr_size = cparhdr * 16
        load_end = (cp - 1) * 512 + cblp if cblp else cp * 512
        if not cp or cblp >= 512 or not (0x20 <= hdr_size <= load_end <= len(data)):
            raise ImageError(
                f"invalid MZ dimensions (hdr={hdr_size:#x}, end={load_end:#x}, len={len(data):#x})"
            )
        if crlc and (lfarlc < 0x1C or lfarlc + crlc * 4 > hdr_size):
            raise ImageError(f"MZ relocation table outside header (off={lfarlc:#x}, count={crlc})")

        image = data[hdr_size:load_end]
        relocs: dict[int, int] = {}
        reloc_entries: list[tuple[int, int]] = []
        for i in range(crlc):
            off, seg = struct.unpack_from("<HH", data, lfarlc + i * 4)
            reloc_entries.append((off, seg))
            img_off = seg * 16 + off
            if img_off + 2 <= len(image):
                relocs[img_off] = struct.unpack_from("<H", image, img_off)[0]

        return cls(
            raw=data,
            header_size=hdr_size,
            load_end=load_end,
            image=image,
            relocs=relocs,
            reloc_entries=reloc_entries,
            min_alloc=min_alloc,
            max_alloc=max_alloc,
            ss=ss,
            sp=sp,
            ip=ip,
            cs=cs,
            checksum=checksum,
            reloc_table_off=lfarlc,
            overlay_num=ovno,
        )

    @property
    def trailing(self) -> bytes:
        return self.raw[self.load_end:]

    def read_u16(self, img_off: int) -> int:
        return struct.unpack_from("<H", self.image, img_off)[0]

    def build_mz(
        image: bytes,
        reloc_entries: list[tuple[int, int]],
        *,
        cs: int,
        ip: int,
        ss: int,
        sp: int,
        min_alloc: int = 0,
        max_alloc: int = 0xFFFF,
        checksum: int = 0,
        overlay_num: int = 0,
        header_paragraphs: int | None = None,
        trailing: bytes = b"",
    ) -> bytes:
        """Assemble a valid DOS MZ executable from load-module bytes and relocations."""
        reloc_off = 0x1C
        min_hdr = reloc_off + len(reloc_entries) * 4
        min_paras = max(2, (min_hdr + 15) // 16)
        if header_paragraphs is None:
            hdr_paras = min_paras
        else:
            if header_paragraphs < min_paras:
                raise ImageError(f"header_paragraphs {header_paragraphs} too small for {len(reloc_entries)} relocs")
            hdr_paras = header_paragraphs
        hdr_size = hdr_paras * 16
        total_load = hdr_size + len(image)
        cblp = total_load % 512
        cp = (total_load + 511) // 512
        hdr = bytearray(hdr_size)
        struct.pack_into(
            "<2s13H",
            hdr,
            0,
            b"MZ",
            cblp,
            cp,
            len(reloc_entries),
            hdr_paras,
            min_alloc,
            max_alloc,
            ss,
            sp,
            checksum,
            ip,
            cs,
            reloc_off,
            overlay_num,
        )
        for i, (off, seg) in enumerate(reloc_entries):
            struct.pack_into("<HH", hdr, reloc_off + i * 4, off, seg)
        return bytes(hdr) + image + trailing


# ---------------------------------------------------------------- Microsoft EXEPACK

def _find_exepack_header(mz: MZImage) -> tuple[int, int, int, int, int, int, int, int, int] | None:
    """Locate an EXEPACK stub header at CS:0000 inside the load module.

    Returns (hdr_off, hdr_len, real_ip, real_cs, exepack_size, real_sp, real_ss, dest_len, skip_len)
    or None if the executable is not EXEPACK-compressed.
    """
    hdr_off = mz.cs * 16
    if hdr_off + 18 > len(mz.image):
        return None
    # Two standard EXEPACK header layouts:
    # - 16-byte header (EXEPACK 4.00 / 4.03): real_ip, real_cs, mem_start, exepack_size,
    #   real_sp, real_ss, dest_len, 'RB' (sig at +14)
    # - 18-byte header (EXEPACK 4.05 / 4.06): adds skip_len before 'RB' (sig at +16)
    if mz.image[hdr_off + 14:hdr_off + 16] == b"RB":
        real_ip, real_cs, _mem_start, exepack_size, real_sp, real_ss, dest_len = struct.unpack_from(
            "<7H", mz.image, hdr_off
        )
        hdr_len = 16
        skip_len = 1
    elif mz.image[hdr_off + 16:hdr_off + 18] == b"RB":
        real_ip, real_cs, _mem_start, exepack_size, real_sp, real_ss, dest_len, skip_len = struct.unpack_from(
            "<8H", mz.image, hdr_off
        )
        hdr_len = 18
    else:
        return None

    # Confirm the classic EXEPACK unpacker signature string sits inside the stub.
    stub_end = min(len(mz.image), hdr_off + max(exepack_size, hdr_len + 0x100))
    if b"Packed file is corrupt" not in mz.image[hdr_off:stub_end]:
        return None
    return (hdr_off, hdr_len, real_ip, real_cs, exepack_size, real_sp, real_ss, dest_len, skip_len)


def is_exepack(data: bytes) -> bool:
    """Return True if data is a Microsoft EXEPACK-compressed DOS MZ executable."""
    try:
        mz = MZImage.parse(data)
    except ImageError:
        return False
    return _find_exepack_header(mz) is not None


def unexepack(data: bytes) -> bytes:
    """Decompress a Microsoft EXEPACK MZ executable into a standard unpacked MZ executable."""
    mz = MZImage.parse(data)
    info = _find_exepack_header(mz)
    if info is None:
        raise ImageError("input is not Microsoft EXEPACK compressed")
    hdr_off, _hdr_len, real_ip, real_cs, exepack_size, real_sp, real_ss, dest_len, skip_len = info

    # Compressed payload sits from 0 to hdr_off (minus trailing 0xFF padding bytes).
    src_end = hdr_off
    while src_end > 0 and mz.image[src_end - 1] == 0xFF:
        src_end -= 1

    # Destination image size is dest_len paragraphs.
    out_size = dest_len * 16
    if out_size < src_end:
        raise ImageError(f"EXEPACK dest_len ({out_size:#x}) smaller than packed stream ({src_end:#x})")
    out = bytearray(out_size)

    src = src_end
    dst = out_size
    while True:
        if src < 3:
            raise ImageError("truncated EXEPACK control record")
        src -= 1
        cmd = mz.image[src]
        src -= 2
        count = struct.unpack_from("<H", mz.image, src)[0]
        kind = cmd & 0xFE
        if kind == 0xB0:  # RLE fill: 1 fill byte precedes count
            if src < 1 or dst < count:
                raise ImageError("EXEPACK fill overrun")
            src -= 1
            fill = mz.image[src]
            dst -= count
            out[dst:dst + count] = bytes([fill]) * count
        elif kind == 0xB2:  # literal copy: count bytes precede count
            if src < count or dst < count:
                raise ImageError("EXEPACK copy overrun")
            src -= count
            dst -= count
            out[dst:dst + count] = mz.image[src:src + count]
        else:
            raise ImageError(f"unknown EXEPACK command byte {cmd:#04x} at {src + 2:#x}")
        if cmd & 0x01:
            break

    # Any prefix before the compressed tail stays verbatim at offset 0.
    if src > 0:
        if src > dst:
            raise ImageError("EXEPACK uncompressed prefix overlaps decompressed tail")
        out[:src] = mz.image[:src]

    # Parse EXEPACK's packed relocation table, located right after the error message in the stub.
    stub = mz.image[hdr_off:hdr_off + exepack_size]
    marker = b"Packed file is corrupt"
    mpos = stub.find(marker)
    if mpos < 0:
        raise ImageError("EXEPACK relocation table marker not found")
    rel_pos = mpos + len(marker)
    # Some EXEPACK versions append a '$' or NUL terminator; skip until table start if needed.
    # Standard EXEPACK puts the 16-section table immediately after "Packed file is corrupt"
    # (22 bytes, which is even-aligned in standard stubs).
    relocs: list[tuple[int, int]] = []
    for section in range(16):
        if rel_pos + 2 > len(stub):
            raise ImageError("truncated EXEPACK relocation table")
        cnt = struct.unpack_from("<H", stub, rel_pos)[0]
        rel_pos += 2
        seg = section * 0x1000
        for _ in range(cnt):
            if rel_pos + 2 > len(stub):
                raise ImageError("truncated EXEPACK relocation entry")
            off = struct.unpack_from("<H", stub, rel_pos)[0]
            rel_pos += 2
            relocs.append((off, seg))

    # Preserve extra min_alloc paragraphs adjusted for expanded image size.
    orig_paras = (len(mz.image) + 15) // 16
    new_paras = (len(out) + 15) // 16
    extra = max(0, orig_paras + mz.min_alloc - new_paras)
    _ = skip_len  # retained for diagnostics; already accounted for by dest_len

    return MZImage.build_mz(
        bytes(out),
        relocs,
        cs=real_cs,
        ip=real_ip,
        ss=real_ss,
        sp=real_sp,
        min_alloc=extra,
        max_alloc=mz.max_alloc,
        trailing=mz.trailing,
    )


# ---------------------------------------------------------------- Turbo Pascal startup & FBOV overlays

@dataclass
class InitCall:
    index: int
    segment: int
    offset: int


@dataclass
class OverlayEntry:
    index: int
    stub_offset: int
    code_offset: int


@dataclass
class OverlayUnit:
    index: int
    stub_segment: int
    file_offset: int
    code_size: int
    fixup_size: int
    entry_count: int
    link: int
    entries: list[OverlayEntry] = field(default_factory=list)
    fixups: list[int] = field(default_factory=list)
    code: bytes = b""

    @property
    def code_sha256(self) -> str:
        return hashlib.sha256(self.code).hexdigest()

    def to_dict(self) -> dict:
        return {
            "overlay": self.index,
            "stub_segment": self.stub_segment,
            "file_offset": self.file_offset,
            "code_size": self.code_size,
            "fixup_size": self.fixup_size,
            "entry_count": self.entry_count,
            "link": self.link,
            "code_sha256": self.code_sha256,
            "entries": [
                {"index": e.index, "stub_offset": e.stub_offset, "code_offset": e.code_offset}
                for e in self.entries
            ],
            "fixups": list(self.fixups),
        }


def init_chain(mz: MZImage) -> list[InitCall]:
    """Walk the far-call (9A off16 seg16) unit initialization chain at CS:IP.

    Turbo Pascal 4.0-7.0 emits one `call far unit_init` per linked unit at the program
    entry point (with `System` first, followed by other RTL/user units in `uses` order).
    """
    p = mz.cs * 16 + mz.ip
    calls: list[InitCall] = []
    idx = 0
    while p + 5 <= len(mz.image) and mz.image[p] == 0x9A:
        off, seg = struct.unpack_from("<HH", mz.image, p + 1)
        calls.append(InitCall(index=idx, segment=seg, offset=off))
        idx += 1
        p += 5
    return calls


def find_tp_overlay_stubs(image: bytes, ovr_len: int | None = None) -> list[OverlayUnit]:
    """Find Turbo Pascal INT 3Fh overlay stub segments in a resident MZ load image.

    Stub segment layout (paragraph-aligned, 32-byte header + 5-byte entry thunks):
      +00  CD 3F        INT 3Fh
      +02  u16          saved return (0 on disk)
      +04  u32          file offset of overlay code inside FBOV stream
      +08  u16          code_size
      +0A  u16          fixup_size (bytes of u16 segment fixup offsets after code)
      +0C  u16          entry_count
      +0E  u16          next/link field
      +10..+1F          runtime loader slots (0 on disk)
      +20  entry[i]     CD 3F <u16 code_offset> 00   (5 bytes per exported entry)
    """
    stubs: list[OverlayUnit] = []
    for p in range(0, len(image) - 0x20, 16):
        if image[p:p + 2] != b"\xcd\x3f":
            continue
        if struct.unpack_from("<H", image, p + 2)[0] != 0:
            continue
        file_off, code_size, fixup_size, entry_count, link = struct.unpack_from("<IHHHH", image, p + 4)
        if code_size == 0 or entry_count == 0 or entry_count > 512:
            continue
        if fixup_size % 2 != 0:
            continue
        if ovr_len is not None and (file_off < 4 or file_off + code_size + fixup_size > ovr_len):
            continue
        if any(image[p + 0x10:p + 0x20]):
            continue
        if p + 0x20 + entry_count * 5 > len(image):
            continue

        entries: list[OverlayEntry] = []
        valid = True
        for i in range(entry_count):
            q = p + 0x20 + i * 5
            if image[q:q + 2] != b"\xcd\x3f" or image[q + 4] != 0:
                valid = False
                break
            code_off = struct.unpack_from("<H", image, q + 2)[0]
            if code_off == 0xFFFF:
                # TP 5.0/5.5 uses 0xFFFF as a sentinel for an empty/unlinked overlay slot.
                continue
            if code_off >= code_size:
                valid = False
                break
            entries.append(OverlayEntry(index=i, stub_offset=0x20 + i * 5, code_offset=code_off))
        if valid:
            stubs.append(
                OverlayUnit(
                    index=0,
                    stub_segment=p // 16,
                    file_offset=file_off,
                    code_size=code_size,
                    fixup_size=fixup_size,
                    entry_count=entry_count,
                    link=link,
                    entries=entries,
                )
            )
    # Deduplicate unlinked stale stub headers (unused overlaid units with 0 entries can copy
    # the preceding unit's header bytes in TPC's linker; real overlays sit on the `link` chain).
    linked_segs = {s.link for s in stubs if s.link != 0}
    by_off: dict[int, OverlayUnit] = {}
    for s in stubs:
        prev = by_off.get(s.file_offset)
        if prev is None or (s.stub_segment in linked_segs and prev.stub_segment not in linked_segs):
            by_off[s.file_offset] = s
    stubs = sorted(by_off.values(), key=lambda s: s.file_offset)
    for i, s in enumerate(stubs):
        s.index = i
    return stubs


def is_tp_fbov(exe_data: bytes, ovr_data: bytes | None = None) -> bool:
    """Return True if exe_data (and optional ovr_data) carries a Turbo Pascal FBOV or TPOV overlay stream."""
    try:
        mz = MZImage.parse(exe_data)
    except ImageError:
        return False
    blob = ovr_data if ovr_data is not None else mz.trailing
    if len(blob) >= 8 and blob[:4] == b"FBOV":
        ovr_len = struct.unpack_from("<I", blob, 4)[0]
        if ovr_len != len(blob) - 8:
            return False
    elif len(blob) >= 4 and blob[:4] == b"TPOV":
        pass
    else:
        return False
    return bool(find_tp_overlay_stubs(mz.image, len(blob)))


def parse_fbov(exe_data: bytes, ovr_data: bytes | None = None) -> tuple[list[OverlayUnit], list[str]]:
    """Parse and validate a Turbo Pascal FBOV (TP 6/7) or TPOV (TP 5.0/5.5/6.0-beta) overlay stream.

    Returns (overlays, errors). When errors is empty, the stub table tiles the overlay file exactly.
    """
    mz = MZImage.parse(exe_data)
    blob = ovr_data if ovr_data is not None else mz.trailing
    errors: list[str] = []
    if len(blob) >= 8 and blob[:4] == b"FBOV":
        header_len = 8
        declared_len = struct.unpack_from("<I", blob, 4)[0]
        if declared_len != len(blob) - 8:
            errors.append(f"FBOV length field {declared_len:#x} != stream length - 8 ({len(blob) - 8:#x})")
    elif len(blob) >= 4 and blob[:4] == b"TPOV":
        header_len = 4
    else:
        return [], [f"overlay stream does not begin with FBOV/TPOV (got {blob[:4]!r})"]

    stubs = find_tp_overlay_stubs(mz.image, len(blob))
    if not stubs:
        errors.append("no Turbo Pascal INT 3Fh overlay stub segments found in load module")
        return [], errors

    expected_off = header_len
    for i, st in enumerate(stubs):
        st.index = i
        if st.file_offset != expected_off:
            errors.append(f"overlay {i} starts at {st.file_offset:#x}, expected {expected_off:#x}")
        code = blob[st.file_offset:st.file_offset + st.code_size]
        fix_raw = blob[st.file_offset + st.code_size:st.file_offset + st.code_size + st.fixup_size]
        if len(code) != st.code_size or len(fix_raw) != st.fixup_size:
            errors.append(f"overlay {i} truncated inside FBOV stream")
            continue
        fixups = list(struct.unpack(f"<{len(fix_raw) // 2}H", fix_raw))
        bad_fix = [o for o in fixups if o + 2 > st.code_size]
        if bad_fix:
            errors.append(f"overlay {i} has fixup offsets outside code: {bad_fix[:5]}")
        st.code = code
        st.fixups = fixups
        expected_off = st.file_offset + st.code_size + st.fixup_size

    if expected_off != len(blob):
        errors.append(f"overlays end at {expected_off:#x} but FBOV stream is {len(blob):#x} bytes")
    return stubs, errors


def build_fbov(overlays: list[tuple[bytes, list[int]]]) -> bytes:
    """Assemble a Turbo Pascal FBOV overlay stream from [(code_bytes, fixup_offsets), ...]."""
    body = bytearray()
    for code, fixups in overlays:
        body.extend(code)
        for off in fixups:
            body.extend(struct.pack("<H", off))
    return b"FBOV" + struct.pack("<I", len(body)) + bytes(body)


def guess_dgroup_para(mz: MZImage, init_calls: list[InitCall]) -> int | None:
    """Heuristically locate DGROUP paragraph from Turbo Pascal System startup.

    In TP 5.x-7.0, the entry point calls System's init first (`9A off seg`), whose prologue loads
    DS from a relocated paragraph via `mov dx, imm16; mov ds, dx` (`BA xx xx 8E DA`, TP 6/7) or
    `mov ax, imm16; mov ds, ax` (`B8 xx xx 8E D8`).
    """
    pat = re.compile(rb"(?:\xba..\x8e\xda|\xb8..\x8e\xd8)", re.S)
    if init_calls:
        first = init_calls[0]
        p = first.segment * 16 + first.offset
        window = mz.image[p:p + 0x60]
        for m in pat.finditer(window):
            imm_off = p + m.start() + 1
            if imm_off in mz.relocs:
                return mz.relocs[imm_off]
    # Fallback: right at CS:IP
    p = mz.cs * 16 + mz.ip
    window = mz.image[p:p + 0x40]
    for m in pat.finditer(window):
        imm_off = p + m.start() + 1
        if imm_off in mz.relocs:
            return mz.relocs[imm_off]
    return None


def inspect_tp(exe_data: bytes, ovr_data: bytes | None = None) -> dict:
    """Return structured Turbo Pascal binary inspection facts."""
    mz = MZImage.parse(exe_data)
    packed_exepack = is_exepack(exe_data)
    calls = [] if packed_exepack else init_chain(mz)
    appended_fbov = is_tp_fbov(exe_data, None)
    separate_fbov = ovr_data is not None and is_tp_fbov(exe_data, ovr_data)
    overlays: list[OverlayUnit] = []
    ovl_errors: list[str] = []
    if separate_fbov:
        overlays, ovl_errors = parse_fbov(exe_data, ovr_data)
    elif appended_fbov:
        overlays, ovl_errors = parse_fbov(exe_data, None)

    dgroup = None if packed_exepack else guess_dgroup_para(mz, calls)
    return {
        "header_size": mz.header_size,
        "load_module_size": len(mz.image),
        "relocations": len(mz.reloc_entries),
        "entry": (mz.cs, mz.ip),
        "stack": (mz.ss, mz.sp),
        "packed_exepack": packed_exepack,
        "init_chain": [{"index": c.index, "segment": c.segment, "offset": c.offset} for c in calls],
        "dgroup_para_guess": dgroup,
        "overlay_mode": "separate" if separate_fbov else ("appended" if appended_fbov else "none"),
        "overlay_count": len(overlays),
        "overlay_errors": ovl_errors,
        "overlays": [o.to_dict() for o in overlays],
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_ins = sub.add_parser("inspect", help="inspect a Turbo Pascal DOS MZ executable (and optional .OVR)")
    p_ins.add_argument("exe")
    p_ins.add_argument("ovr", nargs="?")
    p_ins.add_argument("--json", action="store_true")

    p_unp = sub.add_parser("unpack", help="unpack a Microsoft EXEPACK-compressed executable")
    p_unp.add_argument("packed_exe")
    p_unp.add_argument("out_exe")

    p_ovl = sub.add_parser("overlays", help="validate and optionally extract FBOV overlay units")
    p_ovl.add_argument("exe")
    p_ovl.add_argument("ovr", nargs="?")
    p_ovl.add_argument("--extract", help="directory to write ovlNN.bin and ovlNN.fix")
    p_ovl.add_argument("--json", dest="json_out", help="write JSON manifest to PATH")

    args = ap.parse_args(argv)
    if args.cmd == "unpack":
        with open(args.packed_exe, "rb") as f:
            raw = f.read()
        unpacked = unexepack(raw)
        os.makedirs(os.path.dirname(os.path.abspath(args.out_exe)), exist_ok=True)
        with open(args.out_exe, "wb") as f:
            f.write(unpacked)
        print(f"unpacked {args.packed_exe} ({len(raw)} bytes) -> {args.out_exe} ({len(unpacked)} bytes)")
        return 0

    with open(args.exe, "rb") as f:
        exe_raw = f.read()
    ovr_raw = None
    if getattr(args, "ovr", None):
        with open(args.ovr, "rb") as f:
            ovr_raw = f.read()

    if args.cmd == "inspect":
        info = inspect_tp(exe_raw, ovr_raw)
        if args.json:
            print(json.dumps(info, indent=2))
            return 0
        cs, ip = info["entry"]
        ss, sp = info["stack"]
        print(f"MZ load module: {info['load_module_size']:#x} bytes, {info['relocations']} relocs, "
              f"entry {cs:04X}:{ip:04X}, stack {ss:04X}:{sp:04X}")
        if info["packed_exepack"]:
            print("  packed: Microsoft EXEPACK (run `tpimage.py unpack` first)")
        else:
            print(f"  init chain: {len(info['init_chain'])} unit init far calls")
            for c in info["init_chain"]:
                print(f"    [{c['index']:2d}] {c['segment']:04X}:{c['offset']:04X}")
            if info["dgroup_para_guess"] is not None:
                print(f"  DGROUP paragraph guess: {info['dgroup_para_guess']:#06x}")
        print(f"  overlays: {info['overlay_mode']} ({info['overlay_count']} units)")
        for err in info["overlay_errors"]:
            print(f"  OVERLAY ERROR: {err}")
        return 1 if info["overlay_errors"] else 0

    if args.cmd == "overlays":
        overlays, errors = parse_fbov(exe_raw, ovr_raw)
        if args.extract:
            os.makedirs(args.extract, exist_ok=True)
            for o in overlays:
                with open(os.path.join(args.extract, f"ovl{o.index:02d}.bin"), "wb") as f:
                    f.write(o.code)
                with open(os.path.join(args.extract, f"ovl{o.index:02d}.fix"), "w", encoding="utf-8") as f:
                    f.write("".join(f"{off:04x}\n" for off in o.fixups))
        if args.json_out:
            os.makedirs(os.path.dirname(os.path.abspath(args.json_out)), exist_ok=True)
            with open(args.json_out, "w") as f:
                json.dump([o.to_dict() for o in overlays], f, indent=2)
        for o in overlays:
            print(f"ovl{o.index:02d}: stub={o.stub_segment:04X}:0000 file={o.file_offset:#x} "
                  f"code={o.code_size:#x} fixups={len(o.fixups)} entries={o.entry_count}")
        for err in errors:
            print(f"ERROR: {err}", file=sys.stderr)
        return 1 if errors else 0

    return 0


if __name__ == "__main__":
    sys.exit(main())
