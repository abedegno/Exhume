"""Borland Turbo Pascal .MAP parser, project registries, binary mapper, and skeleton generator.

Handles:
  - Parsing TPC /GS /GP and /GD detailed .MAP files (segments, publics, line numbers, entry).
  - Reading/writing project-level TOML registries:
      * units.toml    (resident, overlay, and RTL unit segments)
      * symbols.toml  (routines: unit, offset, size, name, level, signature, nested)
      * dseg.toml     (DGROUP globals: offset -> name, type, size, unit)
  - Bootstrapping initial registries from any unpacked Turbo Pascal MZ executable (+ optional .OVR).
  - Generating compilable .PAS unit skeletons with `{@stub}` markers in address order.

Usage:
    python3 profiles/turbo-pascal/tools/tpmap.py init [--config PATH] [--force]
    python3 profiles/turbo-pascal/tools/tpmap.py skeleton UNIT [--config PATH] [--force]
    python3 profiles/turbo-pascal/tools/tpmap.py dump-map FILE.MAP
"""
from __future__ import annotations

import argparse
import os
import re
import sys
import tomllib
from dataclasses import dataclass, field

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import tpimage


# ---------------------------------------------------------------- Borland .MAP parser

@dataclass
class MapSegment:
    start: int
    stop: int
    length: int
    name: str
    cls: str

    @property
    def para(self) -> int:
        return self.start // 16


@dataclass
class MapPublic:
    seg: int
    off: int
    name: str

    @property
    def unit(self) -> str:
        if "." in self.name:
            return self.name.split(".", 1)[0].upper()
        return ""

    @property
    def symbol(self) -> str:
        if "." in self.name:
            return self.name.split(".", 1)[1]
        return self.name


@dataclass
class MapLine:
    unit: str
    filename: str
    seg: int
    off: int
    line: int


@dataclass
class MapFile:
    segments: list[MapSegment] = field(default_factory=list)
    publics: list[MapPublic] = field(default_factory=list)
    lines: list[MapLine] = field(default_factory=list)
    entry: tuple[int, int] | None = None
    stub_publics: dict[tuple[int, int], MapPublic] = field(default_factory=dict)

    def segment_by_name(self, name: str, cls: str | None = None) -> MapSegment | None:
        up = name.upper()
        for s in self.segments:
            if s.name.upper() == up and (cls is None or s.cls.upper() == cls.upper()):
                return s
        return None

    def code_segments(self) -> list[MapSegment]:
        return [s for s in self.segments if s.cls.upper() == "CODE"]

    def data_segment(self) -> MapSegment | None:
        return self.segment_by_name("DATA", "DATA")

    def publics_in_segment(self, seg_para: int) -> list[MapPublic]:
        return sorted((p for p in self.publics if p.seg == seg_para), key=lambda p: p.off)

    def public_at(self, seg_para: int, off: int) -> MapPublic | None:
        for p in self.publics:
            if p.seg == seg_para and p.off == off:
                return p
        return None

    def far_public_at(self, seg_para: int, off: int) -> MapPublic | None:
        hit = self.stub_publics.get((seg_para, off))
        if hit is not None:
            return hit
        return self.public_at(seg_para, off)

    def resolve_data(self, offset: int) -> tuple[MapPublic | None, int]:
        """Resolve a DGROUP offset to (nearest public at or below offset, delta)."""
        dseg = self.data_segment()
        if dseg is None:
            return None, offset
        best = None
        for p in self.publics:
            if p.seg == dseg.para and p.off <= offset:
                if best is None or p.off >= best.off:
                    best = p
        if best is None:
            return None, offset
        return best, offset - best.off

    @classmethod
    def parse(cls, text: str) -> "MapFile":
        mf = cls()
        mode = None
        cur_line_unit = ""
        cur_line_file = ""

        seg_re = re.compile(
            r"^\s*([0-9A-Fa-f]+)H\s+([0-9A-Fa-f]+)H\s+([0-9A-Fa-f]+)H\s+(\S+)\s+(\S+)\s*$"
        )
        pub_re = re.compile(r"^\s*([0-9A-Fa-f]{4}):([0-9A-Fa-f]{4})\s+(\S+)\s*$")
        entry_re = re.compile(r"Program entry point at\s+([0-9A-Fa-f]{4}):([0-9A-Fa-f]{4})", re.I)
        line_hdr_re = re.compile(r"^Line numbers for\s+(\S+)\(([^)]+)\)", re.I)
        line_pair_re = re.compile(r"(\d+)\s+([0-9A-Fa-f]{4}):([0-9A-Fa-f]{4})")

        seen_pub: set[tuple[int, int, str]] = set()
        for raw_line in text.splitlines():
            line = raw_line.rstrip()
            if not line.strip():
                continue
            if "Start" in line and "Stop" in line and "Length" in line and "Class" in line:
                mode = "segments"
                continue
            if "Publics by Value" in line or "Publics by Name" in line:
                mode = "publics"
                continue
            m_lh = line_hdr_re.match(line.strip())
            if m_lh:
                mode = "lines"
                cur_line_unit = m_lh.group(1).upper()
                cur_line_file = m_lh.group(2)
                continue
            m_en = entry_re.search(line)
            if m_en:
                mf.entry = (int(m_en.group(1), 16), int(m_en.group(2), 16))
                mode = None
                continue

            if mode == "segments":
                m = seg_re.match(line)
                if m:
                    mf.segments.append(
                        MapSegment(
                            start=int(m.group(1), 16),
                            stop=int(m.group(2), 16),
                            length=int(m.group(3), 16),
                            name=m.group(4),
                            cls=m.group(5),
                        )
                    )
            elif mode == "publics":
                m = pub_re.match(line)
                if m:
                    key = (int(m.group(1), 16), int(m.group(2), 16), m.group(3))
                    if key not in seen_pub:
                        seen_pub.add(key)
                        mf.publics.append(MapPublic(seg=key[0], off=key[1], name=key[2]))
            elif mode == "lines":
                for ln_s, seg_s, off_s in line_pair_re.findall(line):
                    mf.lines.append(
                        MapLine(
                            unit=cur_line_unit,
                            filename=cur_line_file,
                            seg=int(seg_s, 16),
                            off=int(off_s, 16),
                            line=int(ln_s),
                        )
                    )
        mf.publics.sort(key=lambda p: (p.seg, p.off, p.name))
        return mf


# ---------------------------------------------------------------- TOML registries

@dataclass
class UnitEntry:
    id: str                        # unit identifier (e.g. "MAIN", "RES02", "OVL00", "SYSTEM")
    kind: str                      # "program" | "resident" | "overlay" | "rtl"
    segment: int                   # load-module paragraph (resident/program/rtl) or stub paragraph (overlay)
    size: int                      # code segment byte size
    source: str = ""               # relative path under project src (e.g. "RES02.PAS")
    overlay_index: int | None = None
    init_offset: int | None = None
    opts: str = ""                 # optional per-unit TPC switch override
    wip: bool = False


@dataclass
class SymbolEntry:
    unit: str
    name: str
    offset: int                    # byte offset within unit's code segment
    size: int                      # byte size (0 if unknown / inferred to next routine)
    level: str = "L0"              # L0 (unmatched), L1 (draft), L2 (byte-matched)
    signature: str = ""            # Pascal header (e.g. "procedure Foo(x: Integer);")
    is_init: bool = False
    nested_in: str = ""
    stub_offset: int | None = None # overlay stub offset (0x20 + 5*i) if overlaid


@dataclass
class DSegEntry:
    offset: int                    # DS byte offset
    name: str
    pascal_type: str = "Word"
    size: int = 2
    unit: str = ""
    comment: str = ""


def _toml_str(s: str) -> str:
    esc = s.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")
    return f'"{esc}"'


def load_units(path: str) -> list[UnitEntry]:
    if not path or not os.path.exists(path):
        return []
    with open(path, "rb") as f:
        raw = tomllib.loads(f.read().decode("utf-8"))
    out: list[UnitEntry] = []
    for u in raw.get("unit", []):
        out.append(
            UnitEntry(
                id=u["id"].upper(),
                kind=u.get("kind", "resident"),
                segment=int(u["segment"]),
                size=int(u.get("size", 0)),
                source=u.get("source", ""),
                overlay_index=int(u["overlay_index"]) if "overlay_index" in u else None,
                init_offset=int(u["init_offset"]) if "init_offset" in u else None,
                opts=u.get("opts", ""),
                wip=bool(u.get("wip", False)),
            )
        )
    return out


def save_units(path: str, units: list[UnitEntry]) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    lines = ["# Turbo Pascal unit registry (generated/maintained by Exhume turbo-pascal profile)\n"]
    for u in units:
        lines.append("[[unit]]")
        lines.append(f"id = {_toml_str(u.id)}")
        lines.append(f"kind = {_toml_str(u.kind)}")
        lines.append(f"segment = 0x{u.segment:04X}")
        lines.append(f"size = 0x{u.size:X}")
        if u.source:
            lines.append(f"source = {_toml_str(u.source)}")
        if u.overlay_index is not None:
            lines.append(f"overlay_index = {u.overlay_index}")
        if u.init_offset is not None:
            lines.append(f"init_offset = 0x{u.init_offset:04X}")
        if u.opts:
            lines.append(f"opts = {_toml_str(u.opts)}")
        if u.wip:
            lines.append("wip = true")
        lines.append("")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))


def load_symbols(path: str) -> list[SymbolEntry]:
    if not path or not os.path.exists(path):
        return []
    with open(path, "rb") as f:
        raw = tomllib.loads(f.read().decode("utf-8"))
    out: list[SymbolEntry] = []
    for s in raw.get("symbol", []):
        out.append(
            SymbolEntry(
                unit=s["unit"].upper(),
                name=s["name"],
                offset=int(s["offset"]),
                size=int(s.get("size", 0)),
                level=s.get("level", "L0"),
                signature=s.get("signature", ""),
                is_init=bool(s.get("is_init", False)),
                nested_in=s.get("nested_in", ""),
                stub_offset=int(s["stub_offset"]) if "stub_offset" in s else None,
            )
        )
    return out


def save_symbols(path: str, symbols: list[SymbolEntry]) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    lines = ["# Turbo Pascal routine symbol registry (offset & size within unit code segment)\n"]
    for s in sorted(symbols, key=lambda x: (x.unit, x.offset, x.name)):
        lines.append("[[symbol]]")
        lines.append(f"unit = {_toml_str(s.unit)}")
        lines.append(f"name = {_toml_str(s.name)}")
        lines.append(f"offset = 0x{s.offset:04X}")
        lines.append(f"size = 0x{s.size:X}")
        lines.append(f"level = {_toml_str(s.level)}")
        if s.signature:
            lines.append(f"signature = {_toml_str(s.signature)}")
        if s.is_init:
            lines.append("is_init = true")
        if s.nested_in:
            lines.append(f"nested_in = {_toml_str(s.nested_in)}")
        if s.stub_offset is not None:
            lines.append(f"stub_offset = 0x{s.stub_offset:04X}")
        lines.append("")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))


def load_dseg(path: str) -> list[DSegEntry]:
    if not path or not os.path.exists(path):
        return []
    with open(path, "rb") as f:
        raw = tomllib.loads(f.read().decode("utf-8"))
    out: list[DSegEntry] = []
    for g in raw.get("global", []):
        out.append(
            DSegEntry(
                offset=int(g["offset"]),
                name=g["name"],
                pascal_type=g.get("type", "Word"),
                size=int(g.get("size", 2)),
                unit=g.get("unit", ""),
                comment=g.get("comment", ""),
            )
        )
    return out


def save_dseg(path: str, globals_list: list[DSegEntry]) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    lines = ["# Turbo Pascal DGROUP global variable registry\n"]
    for g in sorted(globals_list, key=lambda x: (x.offset, x.name)):
        lines.append("[[global]]")
        lines.append(f"offset = 0x{g.offset:04X}")
        lines.append(f"name = {_toml_str(g.name)}")
        lines.append(f"type = {_toml_str(g.pascal_type)}")
        lines.append(f"size = {g.size}")
        if g.unit:
            lines.append(f"unit = {_toml_str(g.unit)}")
        if g.comment:
            lines.append(f"comment = {_toml_str(g.comment)}")
        lines.append("")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))


# ---------------------------------------------------------------- Binary bootstrapping

def bootstrap_registries(
    exe_data: bytes,
    ovr_data: bytes | None = None,
    *,
    program_name: str = "MAIN",
    dgroup_para: int | None = None,
) -> tuple[list[UnitEntry], list[SymbolEntry], list[DSegEntry]]:
    """Discover resident units, overlay units, and exported entry symbols from a TP binary."""
    mz = tpimage.MZImage.parse(exe_data)
    if tpimage.is_exepack(exe_data):
        raise tpimage.ImageError("executable is EXEPACK-compressed; run `tpimage.py unpack` first")

    calls = tpimage.init_chain(mz)
    overlays: list[tpimage.OverlayUnit] = []
    if ovr_data is not None and tpimage.is_tp_fbov(exe_data, ovr_data):
        overlays, errs = tpimage.parse_fbov(exe_data, ovr_data)
        if errs:
            raise tpimage.ImageError("invalid FBOV overlay stream: " + "; ".join(errs))
    elif tpimage.is_tp_fbov(exe_data, None):
        overlays, errs = tpimage.parse_fbov(exe_data, None)
        if errs:
            raise tpimage.ImageError("invalid appended FBOV overlay stream: " + "; ".join(errs))

    stub_by_seg = {o.stub_segment: o for o in overlays}
    dgroup = dgroup_para if dgroup_para is not None else tpimage.guess_dgroup_para(mz, calls)
    if dgroup is None:
        dgroup = len(mz.image) // 16

    # Collect ALL resident code segment boundaries from entry CS, init chain, MZ relocs, and FBOV fixups.
    resident_segs: set[int] = {mz.cs}
    init_by_seg: dict[int, int] = {}
    for c in calls:
        if c.segment not in stub_by_seg:
            resident_segs.add(c.segment)
            init_by_seg[c.segment] = c.offset
    for seg in mz.relocs.values():
        if seg < dgroup and seg not in stub_by_seg:
            resident_segs.add(seg)
    for o in overlays:
        for fix in o.fixups:
            if fix + 2 <= len(o.code):
                seg = int.from_bytes(o.code[fix:fix + 2], "little")
                if seg < dgroup and seg not in stub_by_seg:
                    resident_segs.add(seg)

    all_boundaries = sorted(resident_segs | set(stub_by_seg.keys()) | {dgroup})

    def _seg_size(para: int) -> int:
        for b in all_boundaries:
            if b > para:
                return (b - para) * 16
        return max(0, len(mz.image) - para * 16)

    units: list[UnitEntry] = []
    symbols: list[SymbolEntry] = []

    # Main program segment
    prog_id = program_name.upper()
    units.append(
        UnitEntry(
            id=prog_id,
            kind="program",
            segment=mz.cs,
            size=_seg_size(mz.cs),
            source=f"{prog_id}.PAS",
            init_offset=mz.ip,
        )
    )
    symbols.append(
        SymbolEntry(
            unit=prog_id,
            name=f"{prog_id.lower()}_entry",
            offset=mz.ip,
            size=max(0, _seg_size(mz.cs) - mz.ip),
            level="L0",
            is_init=True,
        )
    )

    # Resident units discovered from init chain (first is almost always SYSTEM)
    res_idx = 0
    for seg in sorted(resident_segs):
        if seg == mz.cs:
            continue
        is_system = bool(calls and calls[0].segment == seg)
        uid = "SYSTEM" if is_system else f"RES{res_idx:02d}"
        if not is_system:
            res_idx += 1
        sz = _seg_size(seg)
        u_kind = "rtl" if is_system else "resident"
        units.append(
            UnitEntry(
                id=uid,
                kind=u_kind,
                segment=seg,
                size=sz,
                source="" if is_system else f"{uid}.PAS",
                init_offset=init_by_seg.get(seg),
            )
        )
        if not is_system and seg in init_by_seg:
            ioff = init_by_seg[seg]
            symbols.append(
                SymbolEntry(
                    unit=uid,
                    name=f"{uid.lower()}_init",
                    offset=ioff,
                    size=max(0, sz - ioff),
                    level="L0",
                    is_init=True,
                )
            )

    # Overlay units + every exported routine from their INT 3Fh stub thunks
    for o in overlays:
        uid = f"OVL{o.index:02d}"
        units.append(
            UnitEntry(
                id=uid,
                kind="overlay",
                segment=o.stub_segment,
                size=o.code_size,
                source=f"{uid}.PAS",
                overlay_index=o.index,
            )
        )
        sorted_entries = sorted(o.entries, key=lambda e: e.code_offset)
        for idx, e in enumerate(sorted_entries):
            next_off = sorted_entries[idx + 1].code_offset if idx + 1 < len(sorted_entries) else o.code_size
            symbols.append(
                SymbolEntry(
                    unit=uid,
                    name=f"{uid.lower()}_fn_{e.code_offset:04X}",
                    offset=e.code_offset,
                    size=max(0, next_off - e.code_offset),
                    level="L0",
                    signature=f"procedure {uid.lower()}_fn_{e.code_offset:04X};",
                    stub_offset=e.stub_offset,
                )
            )

    units.sort(key=lambda u: (0 if u.kind == "program" else (1 if u.kind != "overlay" else 2), u.segment))
    return units, symbols, []


# ---------------------------------------------------------------- Pascal skeleton generator

def generate_unit_skeleton(
    unit: UnitEntry,
    symbols: list[SymbolEntry],
    *,
    uses: list[str] | None = None,
) -> str:
    """Generate a compilable Turbo Pascal unit skeleton with `{@stub}` routines in address order."""
    unit_syms = sorted(
        (s for s in symbols if s.unit.upper() == unit.id.upper() and not s.nested_in),
        key=lambda s: s.offset,
    )
    procs = [s for s in unit_syms if not s.is_init]
    inits = [s for s in unit_syms if s.is_init]

    lines: list[str] = []
    if unit.kind == "overlay":
        lines.append("{$O+,F+}")
    elif unit.kind == "resident":
        lines.append("{$F+}")
    lines.append(f"unit {unit.id};")
    lines.append("")
    lines.append("interface")
    if uses:
        lines.append("")
        lines.append("uses")
        lines.append("  " + ", ".join(uses) + ";")
    lines.append("")
    for s in procs:
        sig = s.signature.strip() if s.signature.strip() else f"procedure {s.name};"
        if not sig.endswith(";"):
            sig += ";"
        lines.append(sig)
    lines.append("")
    lines.append("implementation")
    lines.append("")
    for s in procs:
        sig = s.signature.strip() if s.signature.strip() else f"procedure {s.name};"
        if not sig.endswith(";"):
            sig += ";"
        lines.append(f"{{@stub}} {sig} {{ {unit.id}:{s.offset:04X} }}")
        lines.append("begin")
        lines.append("end;")
        lines.append("")
    if inits:
        lines.append(f"{{@stub-init}} {{ {unit.id}:{inits[0].offset:04X} }}")
        lines.append("begin")
        lines.append("end.")
    else:
        lines.append("end.")
    lines.append("")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_dm = sub.add_parser("dump-map", help="parse and summarize a Turbo Pascal .MAP file")
    p_dm.add_argument("map_file")

    p_init = sub.add_parser("init", help="bootstrap units.toml, symbols.toml, dseg.toml from target binary")
    p_init.add_argument("--config", help="path to exhume.toml")
    p_init.add_argument("--force", action="store_true", help="overwrite existing registry files")

    p_sk = sub.add_parser("skeleton", help="generate a compilable .PAS unit skeleton from registries")
    p_sk.add_argument("unit", help="unit id (or --all)")
    p_sk.add_argument("--config", help="path to exhume.toml")
    p_sk.add_argument("--force", action="store_true", help="overwrite existing source file")

    args = ap.parse_args(argv)
    if args.cmd == "dump-map":
        with open(args.map_file, encoding="latin-1") as f:
            mf = MapFile.parse(f.read())
        print(f"Segments ({len(mf.segments)}):")
        for s in mf.segments:
            print(f"  {s.start:05X}H..{s.stop:05X}H ({s.length:05X}H) {s.name:<20s} {s.cls}")
        print(f"Publics ({len(mf.publics)}):")
        for p in mf.publics[:50]:
            print(f"  {p.seg:04X}:{p.off:04X}  {p.name}")
        if len(mf.publics) > 50:
            print(f"  ... ({len(mf.publics) - 50} more)")
        if mf.entry:
            print(f"Entry: {mf.entry[0]:04X}:{mf.entry[1]:04X}")
        return 0

    exhume_tools = os.path.normpath(os.path.join(HERE, "..", "..", "..", "tools"))
    if exhume_tools not in sys.path:
        sys.path.insert(0, exhume_tools)
    import config
    import tptc

    cfg = config.load(config.find(args.config))
    s = tptc.Settings.from_config(cfg)

    if args.cmd == "init":
        if not s.exe_path or not os.path.exists(s.exe_path):
            print(f"tpmap: target executable not found: {s.exe_path}", file=sys.stderr)
            return 1
        with open(s.exe_path, "rb") as f:
            exe_raw = f.read()
        ovr_raw = None
        if s.ovr_path and os.path.exists(s.ovr_path):
            with open(s.ovr_path, "rb") as f:
                ovr_raw = f.read()
        units, symbols, dseg = bootstrap_registries(
            exe_raw, ovr_raw, program_name=s.program, dgroup_para=s.dgroup_para
        )
        for path, writer, payload in (
            (s.units_file, save_units, units),
            (s.symbols_file, save_symbols, symbols),
            (s.dseg_file, save_dseg, dseg),
        ):
            if os.path.exists(path) and not args.force:
                print(f"tpmap: keeping existing {path} (use --force to overwrite)")
            else:
                writer(path, payload)
                print(f"tpmap: wrote {path} ({len(payload)} entries)")
        return 0

    if args.cmd == "skeleton":
        units = load_units(s.units_file)
        symbols = load_symbols(s.symbols_file)
        targets = [u for u in units if u.kind in ("resident", "overlay")] if args.unit == "--all" else [
            u for u in units if u.id == args.unit.upper()
        ]
        if not targets:
            print(f"tpmap: unit {args.unit!r} not found in {s.units_file}", file=sys.stderr)
            return 1
        uses = [s.globals_unit] if s.globals_unit else []
        for u in targets:
            out_path = os.path.join(s.src, u.source or f"{u.id}.PAS")
            if os.path.exists(out_path) and not args.force:
                print(f"tpmap: skipping existing {out_path} (use --force to overwrite)")
                continue
            os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
            with open(out_path, "w", encoding="utf-8") as f:
                f.write(generate_unit_skeleton(u, symbols, uses=uses))
            print(f"tpmap: wrote skeleton {out_path}")
        return 0

    return 0


if __name__ == "__main__":
    sys.exit(main())
