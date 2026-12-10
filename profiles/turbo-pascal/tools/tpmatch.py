"""Match Turbo Pascal routines and units against a target DOS binary (profile: turbo-pascal).

    python3 tools/match.py UNIT_OR_SRC [--routine NAME ...] [--all] [--no-build]
                                       [--write] [-v] [--dis UNIT[:ROUTINE]] [--config PATH]

Dispatched from Exhume's `tools/match.py` when `[toolchain] profile = "turbo-pascal"`.

Because Turbo Pascal compiles `.PAS` units into proprietary `.TPU` files and links directly
to `.EXE` (+ optional `FBOV` `.OVR`) without emitting OMF `.OBJ` fixup records, matching uses
a two-pass layout-padding proof:
  - Pass A compiles a tiny driver program referencing the unit's interface routines with TPC.
  - Pass B compiles again with padding bytes injected into every unit's `var` section and a
    padding procedure injected at the start of the target unit's code segment.
  - Any operand that stays identical between Pass A and Pass B is a literal constant and MUST
    match the original binary byte-for-byte.
  - Any operand that moves between Pass A and Pass B (or carries an MZ/FBOV segment fixup) is
    proven to be an address field, and must resolve to the exact same symbol, DGROUP global
    (+ delta), literal pool offset, or segment on both sides.
  - Pre-entry string/set literal pools are compared byte-for-byte; nested routines inside the
    pre-entry region (called via `push bp; push cs; call near`) are matched recursively.
"""
from __future__ import annotations

import argparse
import os
import re
import shutil
import struct
import sys
from dataclasses import dataclass, field

HERE = os.path.dirname(os.path.abspath(__file__))
EXHUME = os.path.normpath(os.path.join(HERE, "..", "..", ".."))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import tpimage
import tpmap
import tptc
import tpx86


# ---------------------------------------------------------------- Target context

@dataclass
class TargetContext:
    settings: tptc.Settings
    mz: tpimage.MZImage
    overlays: list[tpimage.OverlayUnit]
    units: list[tpmap.UnitEntry]
    symbols: list[tpmap.SymbolEntry]
    dseg: list[tpmap.DSegEntry]
    aliases: dict[str, str] = field(default_factory=dict)  # UPPER alias -> UPPER target global

    def __post_init__(self) -> None:
        self.unit_by_id = {u.id.upper(): u for u in self.units}
        self.unit_by_seg = {u.segment: u for u in self.units if u.kind != "overlay"}
        self.ovl_by_stub_seg = {o.stub_segment: o for o in self.overlays}
        self.ovl_unit_by_stub_seg = {u.segment: u for u in self.units if u.kind == "overlay"}
        self.dseg_by_name = {g.name.upper(): g.offset for g in self.dseg}
        self.dseg_by_unit_name: dict[tuple[str, str], int] = {
            (g.unit.upper(), g.name.upper()): g.offset for g in self.dseg if g.unit
        }
        self.dseg_all_by_name: dict[str, list[int]] = {}
        for g in self.dseg:
            self.dseg_all_by_name.setdefault(g.name.upper(), []).append(g.offset)
        self.dseg_by_off = {g.offset: g.name for g in self.dseg}
        self.sym_by_unit_off: dict[tuple[str, int], tpmap.SymbolEntry] = {
            (s.unit.upper(), s.offset): s for s in self.symbols
        }
        self.sym_by_unit_name: dict[tuple[str, str], tpmap.SymbolEntry] = {
            (s.unit.upper(), s.name.upper()): s for s in self.symbols
        }

    def unit_bytes(self, unit: tpmap.UnitEntry) -> tuple[bytes, set[int]]:
        """Return (code_bytes, segment_fixup_offsets_relative_to_unit_start) for unit."""
        if unit.kind == "overlay":
            if unit.overlay_index is None or unit.overlay_index >= len(self.overlays):
                raise tptc.ToolError(f"overlay unit {unit.id} missing overlay index {unit.overlay_index}")
            ovl = self.overlays[unit.overlay_index]
            return ovl.code, set(ovl.fixups)
        start = unit.segment * 16
        end = start + unit.size
        code = self.mz.image[start:end]
        relocs = {off - start for off in self.mz.relocs if start <= off < end}
        return code, relocs

    def resolve_segment_name(self, seg_para: int) -> str | None:
        if self.settings.dgroup_para is not None and seg_para == self.settings.dgroup_para:
            return "DGROUP"
        if seg_para in self.unit_by_seg:
            return self.unit_by_seg[seg_para].id
        if seg_para in self.ovl_unit_by_stub_seg:
            return self.ovl_unit_by_stub_seg[seg_para].id
        return None

    def resolve_dseg_offset(self, name: str) -> int | None:
        """Resolve a global variable name (or `dsXXXX` hex name or `absolute` alias) to original DS offset."""
        cur = name.upper()
        seen: set[str] = set()
        while cur in self.aliases and cur not in seen:
            seen.add(cur)
            cur = self.aliases[cur]
        unit_prefix = ""
        if "." in cur:
            unit_prefix, cur = cur.split(".", 1)
            if (unit_prefix, cur) in self.dseg_by_unit_name:
                return self.dseg_by_unit_name[(unit_prefix, cur)]
        if cur in self.dseg_by_name:
            return self.dseg_by_name[cur]
        m = re.fullmatch(r"DS([0-9A-F]{4})", cur)
        if m:
            return int(m.group(1), 16)
        return None

    def resolve_dseg_offsets(self, name: str) -> list[int]:
        """Resolve a global variable name to all matching original DS offsets (unit-qualified first)."""
        cur = name.upper()
        seen: set[str] = set()
        while cur in self.aliases and cur not in seen:
            seen.add(cur)
            cur = self.aliases[cur]
        if "." in cur:
            unit_prefix, bare = cur.split(".", 1)
            if (unit_prefix, bare) in self.dseg_by_unit_name:
                return [self.dseg_by_unit_name[(unit_prefix, bare)]]
            cur = bare
        if cur in self.dseg_all_by_name:
            return self.dseg_all_by_name[cur]
        m = re.fullmatch(r"DS([0-9A-F]{4})", cur)
        if m:
            return [int(m.group(1), 16)]
        return []

    def resolve_far_target(self, seg_para: int, off: int) -> tuple[str | None, str | None]:
        """Resolve a target binary far address (seg:off) to (unit_id, symbol_name)."""
        if seg_para in self.ovl_by_stub_seg:
            ovl = self.ovl_by_stub_seg[seg_para]
            u = self.ovl_unit_by_stub_seg.get(seg_para)
            uid = u.id if u else f"OVL{ovl.index:02d}"
            for e in ovl.entries:
                if e.stub_offset == off:
                    sym = self.sym_by_unit_off.get((uid, e.code_offset))
                    return uid, (sym.name if sym else f"{uid.lower()}_fn_{e.code_offset:04X}")
            sym = self.sym_by_unit_off.get((uid, off))
            if sym:
                return uid, sym.name
            return uid, None
        u = self.unit_by_seg.get(seg_para)
        if u is None:
            return None, None
        sym = self.sym_by_unit_off.get((u.id, off))
        if sym:
            return u.id, sym.name
        if u.init_offset is not None and off == u.init_offset:
            return u.id, f"{u.id.lower()}_init"
        return u.id, None

    def resolve_near_target(self, unit_id: str, off: int) -> str | None:
        sym = self.sym_by_unit_off.get((unit_id.upper(), off))
        return sym.name if sym else None


def load_target_context(s: tptc.Settings) -> TargetContext:
    if not s.exe_path or not os.path.exists(s.exe_path):
        raise tptc.ToolError(f"target executable not found: {s.exe_path}")
    with open(s.exe_path, "rb") as f:
        exe_raw = f.read()
    ovr_raw = None
    if s.ovr_path and os.path.exists(s.ovr_path):
        with open(s.ovr_path, "rb") as f:
            ovr_raw = f.read()
    mz = tpimage.MZImage.parse(exe_raw)
    overlays: list[tpimage.OverlayUnit] = []
    if ovr_raw is not None and tpimage.is_tp_fbov(exe_raw, ovr_raw):
        overlays, errs = tpimage.parse_fbov(exe_raw, ovr_raw)
        if errs:
            raise tptc.ToolError("overlay validation failed: " + "; ".join(errs))
    elif tpimage.is_tp_fbov(exe_raw, None):
        overlays, errs = tpimage.parse_fbov(exe_raw, None)
        if errs:
            raise tptc.ToolError("appended overlay validation failed: " + "; ".join(errs))

    units = tpmap.load_units(s.units_file)
    symbols = tpmap.load_symbols(s.symbols_file)
    dseg = tpmap.load_dseg(s.dseg_file)

    aliases: dict[str, str] = {}
    if os.path.isdir(s.src):
        for fn in sorted(os.listdir(s.src)):
            if fn.upper().endswith(".PAS"):
                with open(os.path.join(s.src, fn), encoding="latin-1") as f:
                    text = f.read()
                aliases.update(tptc.parse_pascal_directives(text)["absolute_aliases"])

    return TargetContext(
        settings=s,
        mz=mz,
        overlays=overlays,
        units=units,
        symbols=symbols,
        dseg=dseg,
        aliases=aliases,
    )


# ---------------------------------------------------------------- Pass B padding & driver generation

def inject_padding(pascal_source: str, unit_id: str, *, data_pad: int = 64,
                   add_code_pad: bool = False,
                   const_pad: int = 0) -> str:
    """Insert Pass B layout padding into a Pascal unit's interface/implementation safely.

    Never inserts into a procedure/function's local `var` block — only into unit-level
    `interface` (or program-level header before `begin`) so routine stack frames stay identical.
    When `const_pad > 0`, also injects an initialized typed constant in `interface` so static
    DATA typed constants in downstream units shift between Pass A and Pass B.
    """
    out = pascal_source
    if data_pad > 0 or const_pad > 0:
        cpad_block = ""
        if const_pad > 0:
            rows = [",".join("0" for _ in range(min(16, const_pad - i))) for i in range(0, const_pad, 16)]
            body = ",\n    ".join(rows)
            cpad_block = f"\nconst\n  __exhume_cpad_{unit_id.lower()}: array[0..{const_pad - 1}] of Byte = (\n    {body});\n"
        vpad_decl = f"  __exhume_pad_{unit_id.lower()}: array[0..{data_pad - 1}] of Byte;\n" if data_pad > 0 else ""

        def _find_top_level_var(section: str) -> tuple[int, int, str] | None:
            """Find the first top-level `var` section keyword at line start outside (), comments, strings."""
            i = 0
            n = len(section)
            paren_depth = 0
            in_str = False
            while i < n:
                ch = section[i]
                if in_str:
                    if ch == "'":
                        in_str = False
                    elif ch == "\n":
                        in_str = False
                    i += 1
                    continue
                if ch == "'":
                    in_str = True
                    i += 1
                    continue
                if ch == "{":
                    end = section.find("}", i + 1)
                    i = n if end == -1 else end + 1
                    continue
                if ch == "(" and i + 1 < n and section[i + 1] == "*":
                    end = section.find("*)", i + 2)
                    i = n if end == -1 else end + 2
                    continue
                if ch == "(":
                    paren_depth += 1
                    i += 1
                    continue
                if ch == ")":
                    if paren_depth > 0:
                        paren_depth -= 1
                    i += 1
                    continue
                if paren_depth == 0 and (i == 0 or section[i - 1] == "\n"):
                    m_var = re.match(r"([ \t]*)var\b([ \t]*)", section[i:], re.I)
                    if m_var:
                        return i, i + m_var.end(), m_var.group(1)
                i += 1
            return None

        def _insert_pads(section: str) -> str:
            hit = _find_top_level_var(section)
            if hit:
                v_start, v_end, indent = hit
                rest = section[v_end:]
                # Keep __exhume_pad inside the same `var` section while staying safe for `var A, B: Byte;`
                sep = "" if rest.startswith(("\n", "\r")) else f"\n{indent}  "
                return (
                    section[:v_start]
                    + cpad_block
                    + f"{indent}var\n{vpad_decl}"
                    + sep.lstrip("\n")
                    + rest
                )
            vblock = f"\nvar\n{vpad_decl}" if vpad_decl else ""
            return section + cpad_block + vblock + "\n"

        m_impl = re.search(r"^\s*implementation\b[^\n]*\n", out, re.I | re.M)
        if m_impl:
            out = _insert_pads(out[:m_impl.start()]) + out[m_impl.start():]
        else:
            m_var = re.search(r"^([ \t]*)var\b([ \t]*)", out, re.I | re.M)
            if m_var:
                out = _insert_pads(out)
    if add_code_pad:
        pad_proc = (
            "procedure __exhume_pad_code;\n"
            "begin\n"
            "  inline($90/$90/$90/$90/$90/$90/$90/$90);\n"
            "end;\n\n"
        )
        m_impl = re.search(r"^\s*implementation\b[^\n]*\n", out, re.I | re.M)
        if m_impl:
            ins_pos = m_impl.end()
            # Skip optional whitespace/comments and an implementation-section `uses ...;` clause.
            m_uses = re.match(
                r"(?:\s|\{[^}]*\}|\(\*.*?\*\))*uses\b.*?;[ \t]*\r?\n?",
                out[ins_pos:],
                re.I | re.S,
            )
            if m_uses:
                ins_pos += m_uses.end()
            out = out[:ins_pos] + "\n" + pad_proc + out[ins_pos:]
    return out


_USES_RE = re.compile(r"\buses\b(.*?);", re.I | re.S)
_COMMENT_RE = re.compile(r"'[^'\r\n]*'|\{[^}]*\}|\(\*.*?\*\)", re.S)


def _transitive_unit_deps(src_dir: str, root_unit: str) -> set[str]:
    """Return all unit IDs transitively referenced by root_unit (including root_unit)."""
    if not os.path.isdir(src_dir):
        return {root_unit.upper()}
    files = {os.path.splitext(fn)[0].upper(): os.path.join(src_dir, fn)
             for fn in os.listdir(src_dir) if fn.upper().endswith(".PAS")}
    visited: set[str] = set()
    queue: list[str] = [root_unit.upper()]
    while queue:
        uid = queue.pop(0)
        if uid in visited:
            continue
        visited.add(uid)
        path = files.get(uid)
        if not path:
            continue
        with open(path, encoding="latin-1") as f:
            cleaned = _COMMENT_RE.sub(" ", f.read())
        for m in _USES_RE.finditer(cleaned):
            for tok in m.group(1).split(","):
                dep = tok.strip().upper()
                if dep and dep in files and dep not in visited:
                    queue.append(dep)
    return visited


def _transitive_overlay_deps(src_dir: str, root_unit: str, overlay_ids: set[str]) -> list[str]:
    """Return overlay unit IDs transitively referenced by root_unit (including root_unit if overlaid)."""
    if not overlay_ids or not os.path.isdir(src_dir):
        return []
    files = {os.path.splitext(fn)[0].upper(): os.path.join(src_dir, fn)
             for fn in os.listdir(src_dir) if fn.upper().endswith(".PAS")}
    visited: set[str] = set()
    queue: list[str] = [root_unit.upper()]
    found: list[str] = []
    while queue:
        uid = queue.pop(0)
        if uid in visited:
            continue
        visited.add(uid)
        if uid in overlay_ids and uid not in found:
            found.append(uid)
        path = files.get(uid)
        if not path:
            continue
        with open(path, encoding="latin-1") as f:
            cleaned = _COMMENT_RE.sub(" ", f.read())
        for m in _USES_RE.finditer(cleaned):
            for tok in m.group(1).split(","):
                dep = tok.strip().upper()
                if dep and dep in files and dep not in visited:
                    queue.append(dep)
    return found


def _adaptive_pad_schedule(initial_pad: int) -> list[tuple[int, bool]]:
    """Return Pass B (data_pad, selective_deps_only) retry schedule on DGROUP overflow."""
    if initial_pad <= 0:
        return [(0, False)]
    pads: list[int] = [initial_pad]
    cur = initial_pad
    while cur > 2:
        cur = max(2, cur // 2)
        if cur not in pads:
            pads.append(cur)
    schedule: list[tuple[int, bool]] = [(p, False) for p in pads]
    # Final fallback: pad only transitive unit dependencies + globals_unit, clamped <= initial_pad
    for sel_pad in (min(initial_pad, 4), min(initial_pad, 2)):
        pair = (sel_pad, True)
        if pair not in schedule:
            schedule.append(pair)
    return schedule


def generate_match_driver(unit: tpmap.UnitEntry, routine_names: list[str], *,
                          globals_unit: str = "", rtl_units: tuple[str, ...] = (),
                          extra_data_pad: int = 0,
                          overlay_deps: list[str] | None = None,
                          ref_globals_cpad: bool = False) -> str:
    """Generate MATCHDRV.PAS referencing every target routine so TPC's smart linker keeps them."""
    ovls = list(overlay_deps or ([] if unit.kind != "overlay" else [unit.id]))
    uses: list[str] = []
    if ovls and "OVERLAY" not in [u.upper() for u in uses]:
        uses.append("Overlay")
    if globals_unit and globals_unit.upper() != unit.id.upper():
        uses.append(globals_unit)
    for ovl in ovls:
        if ovl.upper() not in [u.upper() for u in uses]:
            uses.append(ovl)
    if unit.id.upper() not in [u.upper() for u in uses]:
        uses.append(unit.id)

    lines = ["program MATCHDRV;", "uses"]
    for i in range(0, len(uses), 8):
        chunk = ", ".join(uses[i:i + 8])
        suffix = ";" if i + 8 >= len(uses) else ","
        lines.append("  " + chunk + suffix)
    for ovl in ovls:
        lines.append(f"{{$O {ovl}}}")
    if extra_data_pad > 0:
        rows = [",".join("0" for _ in range(min(16, extra_data_pad - i))) for i in range(0, extra_data_pad, 16)]
        body = ",\n    ".join(rows)
        lines += ["const", f"  __exhume_drv_cpad: array[0..{extra_data_pad - 1}] of Byte = (\n    {body});"]
    lines += ["var"]
    if extra_data_pad > 0:
        lines.append(f"  __exhume_drv_pad: array[0..{extra_data_pad - 1}] of Byte;")
    lines += ["  __keep: Pointer;", "begin"]
    if extra_data_pad > 0:
        lines.append("  __keep := @__exhume_drv_pad;")
        lines.append("  __keep := @__exhume_drv_cpad;")
        if ref_globals_cpad and globals_unit:
            lines.append(f"  __keep := @{globals_unit}.__exhume_cpad_{globals_unit.lower()};")
    for name in routine_names:
        lines.append(f"  __keep := @{unit.id}.{name};")
    lines.append("end.")
    lines.append("")
    return "\n".join(lines)


# ---------------------------------------------------------------- Two-pass instruction comparator

@dataclass
class DiffItem:
    offset: int          # offset relative to routine entry
    kind: str            # "length" | "opcode" | "const" | "global" | "call" | "segment" | "literal" | "pool"
    detail: str
    orig_asm: str = ""
    cand_asm: str = ""


@dataclass
class RoutineMatchResult:
    unit: str
    name: str
    orig_offset: int
    orig_size: int
    cand_size: int
    matched: bool
    is_stub: bool = False
    pool_bytes: int = 0
    nested_matched: int = 0
    diffs: list[DiffItem] = field(default_factory=list)


@dataclass
class UnitMatchResult:
    unit: str
    routines: list[RoutineMatchResult] = field(default_factory=list)
    whole_unit_matched: bool = False
    whole_unit_notes: list[str] = field(default_factory=list)
    pass_b_notes: list[str] = field(default_factory=list)

    @property
    def matched_count(self) -> int:
        return sum(1 for r in self.routines if r.matched and not r.is_stub)

    @property
    def non_stub_count(self) -> int:
        return sum(1 for r in self.routines if not r.is_stub)

    @property
    def matched_bytes(self) -> int:
        return sum(r.orig_size + r.pool_bytes for r in self.routines if r.matched and not r.is_stub)

    @property
    def total_bytes(self) -> int:
        return sum(r.orig_size + r.pool_bytes for r in self.routines)

    @property
    def ok(self) -> bool:
        return self.non_stub_count > 0 and all(r.matched for r in self.routines if not r.is_stub)


def _names_equivalent(orig_name: str | None, cand_name: str | None, unit_id: str = "") -> bool:
    if not orig_name or not cand_name:
        return False
    a = orig_name.upper()
    b = cand_name.upper()
    if a == b:
        return True
    # Strip unit prefix ("UNIT.SYM" vs "SYM")
    if "." in a:
        a = a.split(".", 1)[1]
    if "." in b:
        b = b.split(".", 1)[1]
    return a == b


def _resolve_cand_segment(map_a: tpmap.MapFile, seg_para: int) -> str | None:
    dseg = map_a.data_segment()
    if dseg is not None and dseg.para == seg_para:
        return "DGROUP"
    # Prefer non-empty segments: data-only units (e.g. OBVVARS) emit 0-length CODE rows sharing
    # the same start paragraph as the next real segment (such as SYSTEM).
    for seg in map_a.segments:
        if seg.length > 0 and seg.para == seg_para:
            return seg.name.upper()
    for seg in map_a.segments:
        if seg.para == seg_para:
            return seg.name.upper()
    return None


_STATIC_LINK_PUSH_OPCODES = {0x50, 0x51, 0x52, 0x53, 0x55, 0x56, 0x57}


def _is_static_link_push(ins: tpx86.Insn, allow_sibling: bool) -> bool:
    if ins.opcode == 0x55:  # push bp (parent -> child)
        return True
    if not allow_sibling:
        return False
    return (
        ins.opcode in _STATIC_LINK_PUSH_OPCODES
        or (ins.opcode == 0xFF and ins.modrm is not None and ((ins.modrm >> 3) & 7) == 6 and ins.uses_bp)
    )


def _routine_code_end(code: bytes, start: int, limit: int) -> int:
    """Return the byte offset right after a routine's final return within [start, limit]."""
    if start >= limit:
        return limit
    insns = tpx86.decode_all(code[start:limit])
    max_tgt = start
    for ins in insns:
        end_off = start + ins.offset + len(ins.raw)
        if (ins.is_jmp_near or ins.is_cond_jmp) and ins.branch_span:
            tgt = ins.near_target(start)
            if tgt is not None and start <= tgt < limit and tgt > max_tgt:
                max_tgt = tgt
        if ins.opcode in (0xCB, 0xCA, 0xC3, 0xC2) and end_off > max_tgt:
            return end_off
    return limit


def _find_nested_calls(
    insns: list[tpx86.Insn],
    routine_base: int,
    pre_start: int,
    *,
    upper_bound: int | None = None,
    allow_sibling: bool = False,
) -> list[int]:
    """Detect Turbo Pascal nested routines called via `push <sl>; push cs; call near` into [pre_start, upper_bound)."""
    hi = routine_base if upper_bound is None else upper_bound
    targets: list[int] = []
    for idx in range(2, len(insns)):
        i0, i1, i2 = insns[idx - 2], insns[idx - 1], insns[idx]
        if _is_static_link_push(i0, allow_sibling) and i1.opcode == 0x0E and i2.is_call_near and i2.branch_span:
            tgt = i2.near_target(routine_base)
            if tgt is not None and pre_start <= tgt < hi and tgt not in targets:
                targets.append(tgt)
    return sorted(targets)


def _find_nested_calls_transitive(
    code: bytes,
    root_insns: list[tpx86.Insn],
    routine_base: int,
    pre_start: int,
) -> list[int]:
    """Find all nested routines in [pre_start, routine_base), including sibling & doubly-nested callees."""
    found: set[int] = set(_find_nested_calls(root_insns, routine_base, pre_start))
    scanned: set[int] = set()
    while True:
        pending = sorted(found - scanned)
        if not pending:
            break
        ordered = sorted(found)
        for tgt in pending:
            scanned.add(tgt)
            idx = ordered.index(tgt)
            limit = ordered[idx + 1] if idx + 1 < len(ordered) else routine_base
            code_end = _routine_code_end(code, tgt, limit)
            sub_insns = tpx86.decode_all(code[tgt:code_end])
            for child in _find_nested_calls(
                sub_insns,
                tgt,
                pre_start,
                upper_bound=routine_base,
                allow_sibling=True,
            ):
                if child != tgt and child not in found:
                    found.add(child)
    return sorted(found)


def _build_data_pub_shifts(
    map_a: tpmap.MapFile,
    map_b: tpmap.MapFile | None,
) -> list[tuple[tpmap.MapPublic, int]]:
    """Precompute (pub_a, (pub_b.off - pub_a.off) & 0xFFFF) for every DATA public present in both maps."""
    dseg_a = map_a.data_segment()
    if dseg_a is None:
        return []
    pubs_a = [p for p in map_a.publics if p.seg == dseg_a.para]
    if map_b is None:
        return [(p, 0) for p in pubs_a]
    dseg_b = map_b.data_segment()
    if dseg_b is None:
        return [(p, 0) for p in pubs_a]
    b_by_name = {p.name.upper(): p.off for p in map_b.publics if p.seg == dseg_b.para}
    out: list[tuple[tpmap.MapPublic, int]] = []
    for p in pubs_a:
        bo = b_by_name.get(p.name.upper())
        if bo is not None:
            out.append((p, (bo - p.off) & 0xFFFF))
    return out


def _dgroup_bytes_match(
    target_ctx: TargetContext,
    map_a: tpmap.MapFile,
    cand_a_mz: tpimage.MZImage,
    orig_off: int,
    cand_off: int,
    size: int,
) -> bool:
    """Verify `size` initialized DGROUP bytes match between orig and cand_a (allowing matching segment relocs)."""
    if size <= 0 or target_ctx.settings.dgroup_para is None:
        return False
    dseg_a = map_a.data_segment()
    if dseg_a is None:
        return False
    o_base = target_ctx.settings.dgroup_para * 16 + orig_off
    c_base = dseg_a.start + cand_off
    if o_base < 0 or c_base < 0 or o_base + size > len(target_ctx.mz.image) or c_base + size > len(cand_a_mz.image):
        return False
    o_buf = target_ctx.mz.image[o_base:o_base + size]
    c_buf = cand_a_mz.image[c_base:c_base + size]
    if o_buf == c_buf:
        return True
    i = 0
    while i < size:
        if o_buf[i] == c_buf[i]:
            i += 1
            continue
        if (
            i + 2 <= size
            and (o_base + i) in target_ctx.mz.relocs
            and (c_base + i) in cand_a_mz.relocs
        ):
            o_seg = struct.unpack_from("<H", o_buf, i)[0]
            c_seg = struct.unpack_from("<H", c_buf, i)[0]
            o_sn = target_ctx.resolve_segment_name(o_seg)
            c_sn = _resolve_cand_segment(map_a, c_seg)
            if o_sn and c_sn and o_sn == c_sn:
                i += 2
                continue
        return False
    return True


def _match_dgroup_offset(
    *,
    map_a: tpmap.MapFile,
    map_b: tpmap.MapFile | None,
    target_ctx: TargetContext,
    val_a: int,
    val_b: int,
    val_o: int,
    unit_id: str,
    data_pub_shifts: list[tuple[tpmap.MapPublic, int]] | None = None,
    cand_a_mz: tpimage.MZImage | None = None,
    allow_negative: bool = True,
    allow_private_const: bool = False,
    allow_vmt: bool = False,
) -> bool:
    """Verify a DGROUP 16-bit offset (public global, negative-base indexed array, private const, or VMT)."""
    # (1) Nearest preceding public symbol (positive delta, 16-bit wrapped, unit-qualified first)
    pub, delta = map_a.resolve_data(val_a)
    if pub is not None:
        for expected in target_ctx.resolve_dseg_offsets(pub.name):
            if ((expected + delta) & 0xFFFF) == val_o:
                return True

    # (2) Negative-base / 16-bit wrapped indexed array (`arr - low * elem_size + field_off`)
    if allow_negative and map_b is not None:
        obs_shift = (val_b - val_a) & 0xFFFF
        shifts = data_pub_shifts if data_pub_shifts is not None else _build_data_pub_shifts(map_a, map_b)
        for pub_a, pub_shift in shifts:
            if pub_shift != obs_shift:
                continue
            sdelta = ((val_a - pub_a.off + 0x8000) & 0xFFFF) - 0x8000
            if -0x1000 <= sdelta < 0:
                for expected in target_ctx.resolve_dseg_offsets(pub_a.name):
                    if ((expected + sdelta) & 0xFFFF) == val_o:
                        return True

    # (3) Private/local static-DATA typed constant or VMT verified byte-for-byte against EXE DGROUP
    if cand_a_mz is not None and (allow_private_const or allow_vmt):
        for g in target_ctx.dseg:
            if g.size <= 0:
                continue
            if (allow_vmt and g.offset == val_o and g.size >= 4
                    and target_ctx.settings.dgroup_para is not None):
                o_base = target_ctx.settings.dgroup_para * 16 + g.offset
                if o_base + 4 <= len(target_ctx.mz.image):
                    obj_sz, neg_sz = struct.unpack_from("<HH", target_ctx.mz.image, o_base)
                    if (obj_sz != 0 and ((obj_sz + neg_sz) & 0xFFFF) == 0
                            and _dgroup_bytes_match(target_ctx, map_a, cand_a_mz, g.offset, val_a, g.size)):
                        return True
            if allow_private_const and val_a != val_b:
                if g.unit and g.unit.upper() != unit_id.upper():
                    continue
                sdiff = ((val_o - g.offset + 0x8000) & 0xFFFF) - 0x8000
                if -0x100 <= sdiff < g.size:
                    cand_g_off = (val_a - sdiff) & 0xFFFF
                    if _dgroup_bytes_match(target_ctx, map_a, cand_a_mz, g.offset, cand_g_off, g.size):
                        return True
        # Also allow unnamed local typed constants when moving in static DATA and exact bytes match
        if allow_private_const and val_a != val_b and target_ctx.settings.dgroup_para is not None:
            dseg_a = map_a.data_segment()
            if dseg_a is not None:
                o_start = target_ctx.settings.dgroup_para * 16 + val_o
                c_start = dseg_a.start + val_a
                # Only for initialized static DATA before the first public data symbol (or before BSS)
                first_pub = min((p.off for p in map_a.publics if p.seg == dseg_a.para), default=0xFFFF)
                if (
                    0 < val_a < first_pub
                    and o_start >= 0
                    and c_start >= 0
                    and c_start < len(cand_a_mz.image)
                    and o_start < len(target_ctx.mz.image)
                ):
                    avail = min(first_pub - val_a, len(cand_a_mz.image) - c_start, len(target_ctx.mz.image) - o_start)
                    if avail >= 8 and _dgroup_bytes_match(target_ctx, map_a, cand_a_mz, val_o, val_a, min(avail, 32)):
                        return True
    return False


def compare_routine_two_pass(
    *,
    unit_id: str,
    name: str,
    orig_code: bytes,
    orig_relocs: set[int],
    orig_base: int,
    orig_size: int,
    cand_a_code: bytes,
    cand_a_relocs: set[int],
    cand_a_base: int,
    cand_a_size: int,
    cand_b_code: bytes,
    cand_b_base: int,
    cand_b_size: int,
    map_a: tpmap.MapFile,
    target_ctx: TargetContext,
    orig_pre_start: int | None = None,
    cand_a_pre_start: int | None = None,
    cand_b_pre_start: int | None = None,
    cand_unit_para: int | None = None,
    orig_file_base: int | None = None,
    map_b: tpmap.MapFile | None = None,
    cand_a_mz: tpimage.MZImage | None = None,
    data_pub_shifts: list[tuple[tpmap.MapPublic, int]] | None = None,
) -> RoutineMatchResult:
    """Prove one routine matches using Pass A vs Pass B layout-padding operand classification."""
    diffs: list[DiffItem] = []

    orig_slice = orig_code[orig_base:orig_base + orig_size]
    cand_a_slice = cand_a_code[cand_a_base:cand_a_base + cand_a_size]
    cand_b_slice = cand_b_code[cand_b_base:cand_b_base + cand_b_size]

    if len(orig_slice) != len(cand_a_slice):
        diffs.append(
            DiffItem(
                offset=0,
                kind="length",
                detail=f"routine size mismatch: original {len(orig_slice)} bytes vs candidate {len(cand_a_slice)} bytes",
            )
        )
        return RoutineMatchResult(
            unit=unit_id, name=name, orig_offset=orig_base, orig_size=orig_size,
            cand_size=cand_a_size, matched=False, diffs=diffs,
        )

    if len(cand_a_slice) != len(cand_b_slice):
        diffs.append(
            DiffItem(
                offset=0,
                kind="length",
                detail=f"Pass A ({len(cand_a_slice)}B) and Pass B ({len(cand_b_slice)}B) differ in routine size",
            )
        )
        return RoutineMatchResult(
            unit=unit_id, name=name, orig_offset=orig_base, orig_size=orig_size,
            cand_size=cand_a_size, matched=False, diffs=diffs,
        )

    if orig_file_base is not None and target_ctx.settings.known_diffs:
        patched = bytearray(orig_slice)
        changed = False
        for file_off, (exp_orig, exp_built) in target_ctx.settings.known_diffs.items():
            rel = file_off - orig_file_base
            if 0 <= rel < len(patched) and patched[rel] == exp_orig and cand_a_slice[rel] == exp_built:
                patched[rel] = exp_built
                changed = True
        if changed:
            orig_slice = bytes(patched)

    ins_o_list = tpx86.decode_all(orig_slice)
    ins_a_list = tpx86.decode_all(cand_a_slice)
    ins_b_list = tpx86.decode_all(cand_b_slice)

    if len(ins_o_list) != len(ins_a_list) or len(ins_a_list) != len(ins_b_list):
        diffs.append(
            DiffItem(
                offset=0,
                kind="opcode",
                detail=(
                    f"instruction count mismatch: orig={len(ins_o_list)}, "
                    f"passA={len(ins_a_list)}, passB={len(ins_b_list)}"
                ),
            )
        )
        return RoutineMatchResult(
            unit=unit_id, name=name, orig_offset=orig_base, orig_size=orig_size,
            cand_size=cand_a_size, matched=False, diffs=diffs,
        )

    cand_seg_para = cand_unit_para
    if cand_seg_para is None:
        seg_a = map_a.segment_by_name(unit_id, "CODE")
        cand_seg_para = seg_a.para if seg_a else 0

    if data_pub_shifts is None and map_b is not None:
        data_pub_shifts = _build_data_pub_shifts(map_a, map_b)

    for ins_idx, (io, ia, ib) in enumerate(zip(ins_o_list, ins_a_list, ins_b_list)):
        if io.length != ia.length or io.opcode != ia.opcode or ia.length != ib.length:
            diffs.append(
                DiffItem(
                    offset=io.offset,
                    kind="opcode",
                    detail=f"opcode/length mismatch at +{io.offset:04X}: orig={io.raw.hex()} vs cand={ia.raw.hex()}",
                    orig_asm=tpx86.format_insn(io, orig_base),
                    cand_asm=tpx86.format_insn(ia, cand_a_base),
                )
            )
            continue

        checked_bytes: set[int] = set()

        # 1. Far call / jump (9A / EA)
        if ia.far_span is not None and io.far_span is not None:
            opos, spos = ia.far_span
            checked_bytes.update((opos, opos + 1, spos, spos + 1))
            c_seg, c_off = ia.far_target()
            o_seg, o_off = io.far_target()
            c_pub = map_a.far_public_at(c_seg, c_off)
            c_unit = _resolve_cand_segment(map_a, c_seg)
            o_unit, o_sym = target_ctx.resolve_far_target(o_seg, o_off)

            c_sym_name = c_pub.name if c_pub else None
            # RTL calls: match if both target the same RTL unit (e.g. SYSTEM/CRT/DOS/OVERLAY)
            # when individual RTL symbols aren't named or are synthesized unit init markers.
            rtl_ok = (
                c_unit is not None
                and o_unit is not None
                and c_unit == o_unit
                and c_unit in target_ctx.settings.rtl_units
                and (o_sym is None or o_sym.lower().endswith("_init"))
            )
            init_ok = (
                c_unit is not None
                and o_unit is not None
                and c_unit == o_unit
                and c_sym_name == "@"
                and o_sym is not None
                and o_sym.lower().endswith("_init")
            )
            oop_method_ok = False
            if (
                not rtl_ok
                and not init_ok
                and c_sym_name is None
                and c_unit is not None
                and o_unit is not None
                and c_unit == o_unit
                and o_sym is not None
                and "." in o_sym
                and c_off == o_off
                and cand_a_mz is not None
            ):
                o_uentry = target_ctx.unit_by_id.get(o_unit.upper())
                c_seg_obj = map_a.segment_by_name(c_unit, "CODE")
                if o_uentry is not None and c_seg_obj is not None and o_uentry.kind != "overlay":
                    o_code_u, _ = target_ctx.unit_bytes(o_uentry)
                    c_start = c_seg_obj.start + c_off
                    if (
                        o_off < len(o_code_u)
                        and c_start < len(cand_a_mz.image)
                        and o_code_u[o_off] == cand_a_mz.image[c_start]
                    ):
                        oop_method_ok = True
            if not rtl_ok and not init_ok and not oop_method_ok and not _names_equivalent(o_sym, c_sym_name, unit_id):
                diffs.append(
                    DiffItem(
                        offset=io.offset,
                        kind="call",
                        detail=(
                            f"far target mismatch at +{io.offset:04X}: "
                            f"orig={o_unit or hex(o_seg)}:{o_sym or hex(o_off)} vs "
                            f"cand={c_unit or hex(c_seg)}:{c_sym_name or hex(c_off)}"
                        ),
                        orig_asm=tpx86.format_insn(io, orig_base),
                        cand_asm=tpx86.format_insn(ia, cand_a_base),
                    )
                )

        # 2. Near branch / call (E8, E9, EB, 7x, E0..E3, 0F 8x)
        if ia.branch_span is not None and io.branch_span is not None:
            bpos, bsz = ia.branch_span
            checked_bytes.update(range(bpos, bpos + bsz))
            o_tgt = io.near_target(orig_base)
            a_tgt = ia.near_target(cand_a_base)
            # Inside routine (or pre-entry nested routine): relative displacement must be identical!
            in_orig_fn = orig_base <= o_tgt < orig_base + orig_size
            in_cand_fn = cand_a_base <= a_tgt < cand_a_base + cand_a_size
            if in_orig_fn and in_cand_fn:
                if (o_tgt - orig_base) != (a_tgt - cand_a_base):
                    diffs.append(
                        DiffItem(
                            offset=io.offset,
                            kind="call",
                            detail=(
                                f"intra-routine branch target mismatch at +{io.offset:04X}: "
                                f"orig=+{o_tgt - orig_base:04X} vs cand=+{a_tgt - cand_a_base:04X}"
                            ),
                            orig_asm=tpx86.format_insn(io, orig_base),
                            cand_asm=tpx86.format_insn(ia, cand_a_base),
                        )
                    )
            else:
                # Check nested call into pre-entry region
                if (
                    orig_pre_start is not None
                    and cand_a_pre_start is not None
                    and orig_pre_start <= o_tgt < orig_base
                    and cand_a_pre_start <= a_tgt < cand_a_base
                ):
                    if (orig_base - o_tgt) != (cand_a_base - a_tgt):
                        diffs.append(
                            DiffItem(
                                offset=io.offset,
                                kind="call",
                                detail=(
                                    f"nested call offset mismatch at +{io.offset:04X}: "
                                    f"orig=-{orig_base - o_tgt:04X} vs cand=-{cand_a_base - a_tgt:04X}"
                                ),
                                orig_asm=tpx86.format_insn(io, orig_base),
                                cand_asm=tpx86.format_insn(ia, cand_a_base),
                            )
                        )
                else:
                    # Cross-routine near call within the same unit
                    o_sym = target_ctx.resolve_near_target(unit_id, o_tgt)
                    c_pub = map_a.public_at(cand_seg_para, a_tgt)
                    c_sym = c_pub.name if c_pub else None
                    b_tgt = ib.near_target(cand_b_base)
                    private_ok = (
                        c_sym is None
                        and (orig_base - o_tgt) == (cand_a_base - a_tgt)
                        and (cand_a_base - a_tgt) == (cand_b_base - b_tgt)
                    )
                    if not private_ok and not _names_equivalent(o_sym, c_sym, unit_id):
                        diffs.append(
                            DiffItem(
                                offset=io.offset,
                                kind="call",
                                detail=(
                                    f"near call target mismatch at +{io.offset:04X}: "
                                    f"orig={o_sym or hex(o_tgt)} vs cand={c_sym or hex(a_tgt)}"
                                ),
                                orig_asm=tpx86.format_insn(io, orig_base),
                                cand_asm=tpx86.format_insn(ia, cand_a_base),
                            )
                        )

        # 3. DS memory displacement (disp16), including indexed globals
        if (
            ia.disp_span is not None
            and io.disp_span is not None
            and ia.disp_span[1] == 2
            and not ia.uses_bp
            and ia.seg_override in (None, "ds")
        ):
            dpos, dsz = ia.disp_span
            val_o = io.read_span_u16(io.disp_span)
            val_a = ia.read_span_u16(ia.disp_span)
            val_b = ib.read_span_u16(ib.disp_span)
            if ia.is_direct_mem or val_a != val_b:
                checked_bytes.update((dpos, dpos + 1))
            if val_a != val_b:
                # Proven DGROUP global reference (moved under Pass B data padding)
                ok_dg = _match_dgroup_offset(
                    map_a=map_a,
                    map_b=map_b,
                    target_ctx=target_ctx,
                    val_a=val_a,
                    val_b=val_b,
                    val_o=val_o,
                    unit_id=unit_id,
                    data_pub_shifts=data_pub_shifts,
                    cand_a_mz=cand_a_mz,
                    allow_negative=True,
                    allow_private_const=True,
                )
                if not ok_dg:
                    pub, delta = map_a.resolve_data(val_a)
                    expected = target_ctx.resolve_dseg_offset(pub.name) if pub else None
                    diffs.append(
                        DiffItem(
                            offset=io.offset,
                            kind="global",
                            detail=(
                                f"DGROUP global mismatch at +{io.offset:04X}: "
                                f"orig DS:{val_o:04X} vs cand {pub.name if pub else '?'}+{delta:#x} "
                                f"(expected DS:{((expected + delta) & 0xFFFF):04X})" if expected is not None else
                                f"DGROUP global unresolved at +{io.offset:04X}: "
                                f"orig DS:{val_o:04X} vs cand {pub.name if pub else hex(val_a)}+{delta:#x}"
                            ),
                            orig_asm=tpx86.format_insn(io, orig_base),
                            cand_asm=tpx86.format_insn(ia, cand_a_base),
                        )
                    )
            elif val_a != val_o:
                # Some RTL initialized DGROUP globals (e.g. OvrResult, FileMode, TextAttr) or
                # typed-const tables sit in static DATA ahead of padding, so Pass A == Pass B.
                ok_static = _match_dgroup_offset(
                    map_a=map_a,
                    map_b=map_b,
                    target_ctx=target_ctx,
                    val_a=val_a,
                    val_b=val_b,
                    val_o=val_o,
                    unit_id=unit_id,
                    data_pub_shifts=data_pub_shifts,
                    cand_a_mz=cand_a_mz,
                    allow_negative=True,
                    allow_private_const=False,
                )
                if ok_static:
                    checked_bytes.update((dpos, dpos + 1))
                elif ia.is_direct_mem:
                    diffs.append(
                        DiffItem(
                            offset=io.offset,
                            kind="const",
                            detail=f"fixed memory displacement mismatch at +{io.offset:04X}: orig={val_o:#06x} vs cand={val_a:#06x}",
                            orig_asm=tpx86.format_insn(io, orig_base),
                            cand_asm=tpx86.format_insn(ia, cand_a_base),
                        )
                    )

        # 4. 16-bit immediate operand (segment fixup, moving offset, or literal constant)
        if ia.imm_span is not None and io.imm_span is not None and ia.imm_span[1] == 2:
            ipos, _ = ia.imm_span
            checked_bytes.update((ipos, ipos + 1))
            val_o = io.read_span_u16(io.imm_span)
            val_a = ia.read_span_u16(ia.imm_span)
            val_b = ib.read_span_u16(ib.imm_span)
            o_is_reloc = (orig_base + io.offset + ipos) in orig_relocs
            a_is_reloc = (cand_a_base + ia.offset + ipos) in cand_a_relocs
            if o_is_reloc or a_is_reloc:
                if not (o_is_reloc and a_is_reloc):
                    diffs.append(
                        DiffItem(
                            offset=io.offset,
                            kind="segment",
                            detail=f"relocation presence mismatch at +{io.offset:04X}: orig={o_is_reloc} vs cand={a_is_reloc}",
                            orig_asm=tpx86.format_insn(io, orig_base),
                            cand_asm=tpx86.format_insn(ia, cand_a_base),
                        )
                    )
                else:
                    o_seg_name = target_ctx.resolve_segment_name(val_o)
                    c_seg_name = _resolve_cand_segment(map_a, val_a)
                    if o_seg_name and c_seg_name and o_seg_name != c_seg_name:
                        diffs.append(
                            DiffItem(
                                offset=io.offset,
                                kind="segment",
                                detail=f"segment fixup mismatch at +{io.offset:04X}: orig={o_seg_name} vs cand={c_seg_name}",
                                orig_asm=tpx86.format_insn(io, orig_base),
                                cand_asm=tpx86.format_insn(ia, cand_a_base),
                            )
                        )
            elif val_a != val_b:
                # Moving immediate: could be CS literal pool offset, DGROUP global offset, or routine offset.
                matched_addr = False
                # (a) Pre-entry literal pool offset in this code segment
                if (
                    orig_pre_start is not None
                    and cand_a_pre_start is not None
                    and cand_a_pre_start <= val_a < cand_a_base
                    and orig_pre_start <= val_o < orig_base
                    and (cand_a_base - val_a) == (orig_base - val_o)
                ):
                    matched_addr = True
                elif (
                    orig_pre_start is None
                    and 0 <= val_a < cand_a_base
                    and 0 <= val_o < orig_base
                    and (cand_a_base - val_a) == (orig_base - val_o)
                    and (cand_b_base - val_b) == (cand_a_base - val_a)
                ):
                    # Stub-preceded routine: verify the referenced CS literal bytes match directly.
                    chk_len = min(orig_base - val_o, 1 + orig_code[val_o])
                    if orig_code[val_o:val_o + chk_len] == cand_a_code[val_a:val_a + chk_len]:
                        matched_addr = True
                # (b) DGROUP global address immediate (`mov ax, offset global` / `add di, offset arr - stride`)
                if not matched_addr:
                    if _match_dgroup_offset(
                        map_a=map_a,
                        map_b=map_b,
                        target_ctx=target_ctx,
                        val_a=val_a,
                        val_b=val_b,
                        val_o=val_o,
                        unit_id=unit_id,
                        data_pub_shifts=data_pub_shifts,
                        cand_a_mz=cand_a_mz,
                        allow_negative=True,
                        allow_private_const=True,
                        allow_vmt=True,
                    ):
                        matched_addr = True
                # (c) Routine offset in this unit
                if not matched_addr:
                    c_pub = map_a.public_at(cand_seg_para, val_a)
                    o_sym = target_ctx.resolve_near_target(unit_id, val_o)
                    if _names_equivalent(o_sym, c_pub.name if c_pub else None, unit_id):
                        matched_addr = True
                if not matched_addr:
                    diffs.append(
                        DiffItem(
                            offset=io.offset,
                            kind="literal",
                            detail=(
                                f"moving address immediate mismatch at +{io.offset:04X}: "
                                f"orig={val_o:#06x} vs candA={val_a:#06x} (candB={val_b:#06x})"
                            ),
                            orig_asm=tpx86.format_insn(io, orig_base),
                            cand_asm=tpx86.format_insn(ia, cand_a_base),
                        )
                    )
            elif val_a != val_o:
                # Far procedure pointer offset (`@Unit.Proc`): paired with an adjacent relocated segment load
                far_ptr_ok = False
                # CS literal pool offset that did not move under Pass B (the code pad proc is
                # smart-linked away): same distance before the entry and identical pool bytes.
                if (
                    0 <= val_a < cand_a_base
                    and 0 <= val_o < orig_base
                    and (cand_a_base - val_a) == (orig_base - val_o)
                    and (orig_pre_start is None or orig_pre_start <= val_o)
                ):
                    chk_len = min(orig_base - val_o, 1 + orig_code[val_o])
                    if orig_code[val_o:val_o + chk_len] == cand_a_code[val_a:val_a + chk_len]:
                        far_ptr_ok = True
                for nb in (ins_idx - 1, ins_idx + 1):
                    if 0 <= nb < len(ins_a_list):
                        nio, nia = ins_o_list[nb], ins_a_list[nb]
                        if nio.imm_span is not None and nia.imm_span is not None and nia.imm_span[1] == 2:
                            nipos, _ = nia.imm_span
                            if (orig_base + nio.offset + nipos) in orig_relocs and (cand_a_base + nia.offset + nipos) in cand_a_relocs:
                                o_seg_nb = nio.read_span_u16(nio.imm_span)
                                c_seg_nb = nia.read_span_u16(nia.imm_span)
                                c_pub = map_a.far_public_at(c_seg_nb, val_a)
                                _o_u, o_sym = target_ctx.resolve_far_target(o_seg_nb, val_o)
                                if _names_equivalent(o_sym, c_pub.name if c_pub else None, unit_id):
                                    far_ptr_ok = True
                                    break
                if not far_ptr_ok and _match_dgroup_offset(
                    map_a=map_a,
                    map_b=map_b,
                    target_ctx=target_ctx,
                    val_a=val_a,
                    val_b=val_b,
                    val_o=val_o,
                    unit_id=unit_id,
                    data_pub_shifts=data_pub_shifts,
                    cand_a_mz=cand_a_mz,
                    allow_negative=False,
                    allow_private_const=False,
                    allow_vmt=True,
                ):
                    far_ptr_ok = True
                if not far_ptr_ok:
                    diffs.append(
                        DiffItem(
                            offset=io.offset,
                            kind="const",
                            detail=f"constant immediate mismatch at +{io.offset:04X}: orig={val_o:#06x} vs cand={val_a:#06x}",
                            orig_asm=tpx86.format_insn(io, orig_base),
                            cand_asm=tpx86.format_insn(ia, cand_a_base),
                        )
                    )

        # 5. All remaining bytes in the instruction MUST be byte-for-byte identical!
        for bidx in range(io.length):
            if bidx in checked_bytes:
                continue
            if io.raw[bidx] != ia.raw[bidx]:
                diffs.append(
                    DiffItem(
                        offset=io.offset + bidx,
                        kind="opcode",
                        detail=(
                            f"byte mismatch at +{io.offset:04X}[{bidx}]: "
                            f"orig={io.raw[bidx]:02X} vs cand={ia.raw[bidx]:02X}"
                        ),
                        orig_asm=tpx86.format_insn(io, orig_base),
                        cand_asm=tpx86.format_insn(ia, cand_a_base),
                    )
                )
                break

    # 6. Pre-entry region: nested routines & literal pool bytes
    pool_bytes = 0
    nested_matched = 0
    if orig_pre_start is not None and cand_a_pre_start is not None and cand_b_pre_start is not None:
        o_pre_len = orig_base - orig_pre_start
        a_pre_len = cand_a_base - cand_a_pre_start
        b_pre_len = cand_b_base - cand_b_pre_start
        if o_pre_len != a_pre_len or a_pre_len != b_pre_len:
            diffs.append(
                DiffItem(
                    offset=0,
                    kind="pool",
                    detail=f"pre-entry pool/nested region size mismatch: orig={o_pre_len}B vs candA={a_pre_len}B vs candB={b_pre_len}B",
                )
            )
        elif o_pre_len > 0:
            o_nested = _find_nested_calls_transitive(orig_code, ins_o_list, orig_base, orig_pre_start)
            a_nested = _find_nested_calls_transitive(cand_a_code, ins_a_list, cand_a_base, cand_a_pre_start)
            o_rel_nested = [t - orig_pre_start for t in o_nested]
            a_rel_nested = [t - cand_a_pre_start for t in a_nested]
            if o_rel_nested != a_rel_nested:
                diffs.append(
                    DiffItem(
                        offset=0,
                        kind="pool",
                        detail=f"nested routine entries differ: orig={o_rel_nested} vs cand={a_rel_nested}",
                    )
                )
            else:
                def _compare_pre_bytes(o_s: int, a_s: int, b_s: int, length: int) -> DiffItem | None:
                    o_lit = orig_code[o_s:o_s + length]
                    a_lit = cand_a_code[a_s:a_s + length]
                    if o_lit == a_lit:
                        return None
                    b_lit = cand_b_code[b_s:b_s + length]
                    verified: set[int] = set()
                    # Verify relocated far calls (9A off seg) and relocated segment fixups
                    for pos in range(length):
                        # Near call from private code to a named routine of this unit (e.g. a later
                        # entry still laid out differently): verify the target by name.
                        if (
                            pos + 3 <= length and o_lit[pos] == 0xE8 and a_lit[pos] == 0xE8
                            and o_lit[pos + 1:pos + 3] != a_lit[pos + 1:pos + 3]
                            and pos not in verified
                        ):
                            o_tgt = (o_s + pos + 3 + struct.unpack_from("<h", o_lit, pos + 1)[0]) & 0xFFFF
                            a_tgt = (a_s + pos + 3 + struct.unpack_from("<h", a_lit, pos + 1)[0]) & 0xFFFF
                            o_sym = target_ctx.resolve_near_target(unit_id, o_tgt)
                            c_pub = map_a.public_at(cand_seg_para, a_tgt)
                            if o_sym and c_pub and _names_equivalent(o_sym, c_pub.name, unit_id):
                                verified.update((pos + 1, pos + 2))
                        if pos + 5 <= length and o_lit[pos] == 0x9A and a_lit[pos] == 0x9A:
                            if (o_s + pos + 3) in orig_relocs and (a_s + pos + 3) in cand_a_relocs:
                                o_off, o_seg = struct.unpack_from("<HH", o_lit, pos + 1)
                                c_off, c_seg = struct.unpack_from("<HH", a_lit, pos + 1)
                                c_pub = map_a.far_public_at(c_seg, c_off)
                                c_unit = _resolve_cand_segment(map_a, c_seg)
                                o_unit, o_sym = target_ctx.resolve_far_target(o_seg, o_off)
                                c_sym_name = c_pub.name if c_pub else None
                                rtl_ok = (
                                    c_unit is not None and o_unit is not None
                                    and c_unit == o_unit
                                    and c_unit in target_ctx.settings.rtl_units
                                    and (o_sym is None or o_sym.lower().endswith("_init"))
                                )
                                if rtl_ok or _names_equivalent(o_sym, c_sym_name, unit_id):
                                    verified.update((pos + 1, pos + 2, pos + 3, pos + 4))
                        if pos + 2 <= length and (o_s + pos) in orig_relocs and (a_s + pos) in cand_a_relocs:
                            if pos not in verified:
                                o_seg_val = struct.unpack_from("<H", o_lit, pos)[0]
                                c_seg_val = struct.unpack_from("<H", a_lit, pos)[0]
                                o_sn = target_ctx.resolve_segment_name(o_seg_val)
                                c_sn = _resolve_cand_segment(map_a, c_seg_val)
                                if o_sn and c_sn and o_sn == c_sn:
                                    verified.update((pos, pos + 1))
                    # Verify moving or static-DATA 16-bit DGROUP offsets and CS literal offsets in private code
                    pos = 0
                    while pos < length:
                        if pos not in verified and o_lit[pos] != a_lit[pos]:
                            matched_dgroup = False
                            for cand_pos in (pos, pos - 1):
                                if cand_pos < 0 or cand_pos + 2 > length or cand_pos in verified:
                                    continue
                                val_o = struct.unpack_from("<H", o_lit, cand_pos)[0]
                                val_a = struct.unpack_from("<H", a_lit, cand_pos)[0]
                                val_b = struct.unpack_from("<H", b_lit, cand_pos)[0]
                                moved = val_b != val_a
                                # (a) CS literal pool offset in this pre-entry region (same distance before entry)
                                if (
                                    orig_pre_start is not None
                                    and cand_a_pre_start is not None
                                    and cand_a_pre_start <= val_a < cand_a_base
                                    and orig_pre_start <= val_o < orig_base
                                    and (cand_a_base - val_a) == (orig_base - val_o)
                                    and (not moved or (cand_b_base - val_b) == (cand_a_base - val_a))
                                ):
                                    chk_len = min(orig_base - val_o, 1 + orig_code[val_o])
                                    if orig_code[val_o:val_o + chk_len] == cand_a_code[val_a:val_a + chk_len]:
                                        verified.update((cand_pos, cand_pos + 1))
                                        pos = cand_pos + 2
                                        matched_dgroup = True
                                        break
                                # (b) DGROUP global / negative-base / local typed-const offset
                                if _match_dgroup_offset(
                                    map_a=map_a,
                                    map_b=map_b,
                                    target_ctx=target_ctx,
                                    val_a=val_a,
                                    val_b=val_b,
                                    val_o=val_o,
                                    unit_id=unit_id,
                                    data_pub_shifts=data_pub_shifts,
                                    cand_a_mz=cand_a_mz,
                                    allow_negative=True,
                                    allow_private_const=moved,
                                ):
                                    verified.update((cand_pos, cand_pos + 1))
                                    pos = cand_pos + 2
                                    matched_dgroup = True
                                    break
                            if matched_dgroup:
                                continue
                            return DiffItem(
                                offset=o_s + pos - orig_base,
                                kind="pool",
                                detail=(
                                    f"pre-entry byte mismatch at {o_s + pos:04X}: "
                                    f"orig={o_lit[pos]:02X} vs cand={a_lit[pos]:02X} "
                                    f"(candidate offset {a_s + pos:04X})"
                                ),
                            )
                        pos += 1
                    return None

                # Partition pre-entry region into [literal/private bytes] + [nested routines]
                cursor = 0
                for idx, rel_start in enumerate(o_rel_nested):
                    # Any literal/private-code bytes before this nested routine must match
                    if rel_start > cursor:
                        seg_len = rel_start - cursor
                        pool_bytes += seg_len
                        diff = _compare_pre_bytes(
                            orig_pre_start + cursor, cand_a_pre_start + cursor, cand_b_pre_start + cursor, seg_len
                        )
                        if diff is not None:
                            diffs.append(diff)
                    rel_end = o_rel_nested[idx + 1] if idx + 1 < len(o_rel_nested) else o_pre_len
                    o_code_end = _routine_code_end(
                        orig_code, orig_pre_start + rel_start, orig_pre_start + rel_end
                    ) - orig_pre_start
                    a_code_end = _routine_code_end(
                        cand_a_code, cand_a_pre_start + rel_start, cand_a_pre_start + rel_end
                    ) - cand_a_pre_start
                    sub_end = o_code_end if (o_code_end == a_code_end and rel_start < o_code_end < rel_end) else rel_end
                    sub = compare_routine_two_pass(
                        unit_id=unit_id,
                        name=f"{name}$nested_{idx}",
                        orig_code=orig_code,
                        orig_relocs=orig_relocs,
                        orig_base=orig_pre_start + rel_start,
                        orig_size=sub_end - rel_start,
                        cand_a_code=cand_a_code,
                        cand_a_relocs=cand_a_relocs,
                        cand_a_base=cand_a_pre_start + rel_start,
                        cand_a_size=sub_end - rel_start,
                        cand_b_code=cand_b_code,
                        cand_b_base=cand_b_pre_start + rel_start,
                        cand_b_size=sub_end - rel_start,
                        map_a=map_a,
                        target_ctx=target_ctx,
                        cand_unit_para=cand_seg_para,
                        map_b=map_b,
                        cand_a_mz=cand_a_mz,
                        data_pub_shifts=data_pub_shifts,
                    )
                    if sub.matched:
                        nested_matched += 1
                        pool_bytes += sub_end - rel_start
                    else:
                        diffs.extend(sub.diffs)
                    cursor = sub_end

                if cursor < o_pre_len:
                    seg_len = o_pre_len - cursor
                    pool_bytes += seg_len
                    diff = _compare_pre_bytes(
                        orig_pre_start + cursor, cand_a_pre_start + cursor, cand_b_pre_start + cursor, seg_len
                    )
                    if diff is not None:
                        diffs.append(diff)

    return RoutineMatchResult(
        unit=unit_id,
        name=name,
        orig_offset=orig_base,
        orig_size=orig_size,
        cand_size=cand_a_size,
        matched=len(diffs) == 0,
        pool_bytes=pool_bytes,
        nested_matched=nested_matched,
        diffs=diffs,
    )


# ---------------------------------------------------------------- Unit matching workflow

def _extract_cand_unit(
    res: tptc.CompileResult,
    unit: tpmap.UnitEntry,
) -> tuple[bytes, set[int], tpmap.MapFile, int, dict[int, int], int | None]:
    """Extract (code_bytes, reloc_offsets, MapFile, seg_para, stub_to_code, init_off) from a TPC compile result.

    For overlay units, TPC's .MAP lists stub offsets (`0x20 + 5*i`); `stub_to_code` maps each
    stub offset to its actual code offset inside the FBOV overlay payload.
    `init_off` is the unit's initialization-section entry offset (if present in the EXE init chain).
    """
    if not res.ok or not res.exe_path or not res.map_path:
        raise tptc.ToolError(f"TPC compilation failed:\n{res.log}")
    with open(res.map_path, encoding="latin-1") as f:
        mf = tpmap.MapFile.parse(f.read())
    with open(res.exe_path, "rb") as f:
        exe_raw = f.read()
    mz = tpimage.MZImage.parse(exe_raw)
    icalls = tpimage.init_chain(mz)

    ovls: list[tpimage.OverlayUnit] = []
    if res.ovr_path and os.path.exists(res.ovr_path):
        with open(res.ovr_path, "rb") as f:
            ovr_raw = f.read()
        ovls, errs = tpimage.parse_fbov(exe_raw, ovr_raw)
        if errs and unit.kind == "overlay":
            raise tptc.ToolError("compiled overlay invalid: " + "; ".join(errs))
        for o in ovls:
            for e in o.entries:
                pub = mf.public_at(o.stub_segment, e.code_offset)
                if pub is not None:
                    mf.stub_publics[(o.stub_segment, e.stub_offset)] = pub

    if unit.kind == "overlay":
        if not ovls:
            raise tptc.ToolError("compiled overlay invalid: no FBOV overlays found")
        seg = mf.segment_by_name(unit.id, "CODE")
        ovl = next((o for o in ovls if seg and o.stub_segment == seg.para), ovls[0])
        stub_to_code = {e.stub_offset: e.code_offset for e in ovl.entries}
        ic = next((c for c in icalls if c.segment == ovl.stub_segment), None)
        init_off = stub_to_code.get(ic.offset, ic.offset) if ic is not None else None
        return ovl.code, set(ovl.fixups), mf, ovl.stub_segment, stub_to_code, init_off

    seg = mf.segment_by_name(unit.id, "CODE")
    if seg is None:
        raise tptc.ToolError(f"unit {unit.id} CODE segment not found in {res.map_path}")
    code = mz.image[seg.start:seg.start + seg.length]
    relocs = {off - seg.start for off in mz.relocs if seg.start <= off < seg.start + seg.length}
    ic = next((c for c in icalls if c.segment == seg.para), None)
    init_off = ic.offset if ic is not None else None
    return code, relocs, mf, seg.para, {}, init_off


def _infer_routine_bounds(
    code_len: int,
    publics: list[tuple[str, int]],
) -> dict[str, tuple[int, int, int]]:
    """Given sorted [(name, entry_off), ...], return {UPPER_NAME: (pre_start, entry_off, size)}."""
    out: dict[str, tuple[int, int, int]] = {}
    ordered = sorted(publics, key=lambda x: x[1])
    prev_end = 0
    for idx, (name, off) in enumerate(ordered):
        next_off = ordered[idx + 1][1] if idx + 1 < len(ordered) else code_len
        # Walk backwards from next_off to trim any pre-entry pool? Wait: without explicit sizes in MAP,
        # each routine's code ends at its final RET/RETF; callers supply explicit sizes from symbols.toml
        # when known, and for candidate MAP we use the routine's actual span up to its next sibling.
        out[name.upper()] = (prev_end, off, max(0, next_off - off))
        prev_end = next_off
    return out


def match_unit(
    tc: tptc.Toolchain,
    target_ctx: TargetContext,
    unit: tpmap.UnitEntry,
    *,
    routines_filter: set[str] | None = None,
    no_build: bool = False,
) -> UnitMatchResult:
    """Compile unit in Pass A + Pass B and verify every non-stub routine against the target binary."""
    s = target_ctx.settings
    src_path = os.path.join(s.src, unit.source or f"{unit.id}.PAS")
    if not os.path.exists(src_path):
        raise tptc.ToolError(f"source file not found for unit {unit.id}: {src_path}")

    with open(src_path, encoding="latin-1") as f:
        src_text = f.read()
    directives = tptc.parse_pascal_directives(src_text)
    stub_names = {n.upper() for n in directives["stubs"]}

    unit_syms = sorted(
        (
            sym for sym in target_ctx.symbols
            if sym.unit == unit.id
            and not sym.nested_in
        ),
        key=lambda sym: sym.offset,
    )
    if not unit_syms:
        raise tptc.ToolError(f"no routines registered for unit {unit.id} in {s.symbols_file}")

    work_root = os.path.join(s.build, "tp", "match", unit.id)
    dir_a = os.path.join(work_root, "pass_a")
    dir_b = os.path.join(work_root, "pass_b")
    is_program = unit.kind == "program"
    main_stem = unit.id if is_program else "MATCHDRV"

    if not no_build:
        os.makedirs(dir_a, exist_ok=True)
        os.makedirs(dir_b, exist_ok=True)

        # Stage all project .PAS / .INC / .OBJ / precompiled .TPU files
        extra_a: dict[str, str] = {}
        raw_sources: dict[str, str] = {}
        pas_files: dict[str, str] = {}
        non_pas_files: dict[str, str] = {}
        pad_stage = os.path.join(work_root, "padded_src")
        os.makedirs(pad_stage, exist_ok=True)

        for fn in sorted(os.listdir(s.src)):
            up = fn.upper()
            full = os.path.join(s.src, fn)
            if not os.path.isfile(full):
                continue
            if up.endswith((".PAS", ".INC", ".OBJ", ".TPU")) and len(os.path.splitext(up)[0]) <= 8:
                extra_a[up] = full
                if up.endswith(".PAS"):
                    pas_files[up] = full
                    with open(full, encoding="latin-1") as f:
                        raw_sources[up] = f.read()
                else:
                    non_pas_files[up] = full

        ovl_ids = {u.id.upper() for u in target_ctx.units if u.kind == "overlay"}
        ovl_deps = [] if is_program else _transitive_overlay_deps(s.src, unit.id, ovl_ids)
        drv_routines = [] if is_program else [sym.name for sym in unit_syms if not sym.is_init]
        if is_program:
            drv_a = extra_a.pop(f"{unit.id}.PAS")
        else:
            drv_text_a = generate_match_driver(
                unit, drv_routines,
                globals_unit=s.globals_unit, rtl_units=s.rtl_units,
                extra_data_pad=0, overlay_deps=ovl_deps,
            )
            drv_a = os.path.join(dir_a, "MATCHDRV.PAS")
            with open(drv_a, "w", encoding="utf-8") as f:
                f.write(drv_text_a)

        opts = unit.opts or directives["opts"] or s.default_opts
        ovl_any = any(u.kind == "overlay" for u in target_ctx.units)
        need_ovr = unit.kind == "overlay" or (is_program and ovl_any)
        # A resident unit can import overlays whose code the smart linker drops.
        # Collect a generated overlay to resolve call stubs, if one survives.
        collect_ovr = unit.kind == "resident" and bool(ovl_deps)
        res_a = tc.compile(dir_a, drv_a, extra_files=extra_a, opts=opts,
                           need_ovr=need_ovr, collect_ovr=collect_ovr)
        if not res_a.ok:
            raise tptc.ToolError(f"Pass A compile failed for {unit.id}:\n{res_a.log}")

        # Pass B: adaptively reduce data_pad (or restrict to transitive deps) if TPC hits
        # Error 49: Data segment too large on large multi-unit programs near 64 KB DGROUP.
        trans_deps: set[str] | None = None
        res_b = None
        pass_b_notes: list[str] = []
        for pad_bytes, selective in _adaptive_pad_schedule(s.data_pad):
            if selective and trans_deps is None:
                trans_deps = _transitive_unit_deps(s.src, unit.id)
                if s.globals_unit:
                    trans_deps.add(s.globals_unit.upper())
            extra_b: dict[str, str] = dict(non_pas_files)
            has_globals_cpad = False
            for up, full in pas_files.items():
                uid = os.path.splitext(up)[0]
                use_dpad = pad_bytes if (not selective or uid in (trans_deps or set())) else 0
                want_cpad = (
                    not is_program
                    and bool(s.globals_unit)
                    and uid == s.globals_unit.upper()
                    and use_dpad > 0
                )
                if want_cpad:
                    has_globals_cpad = True
                padded = inject_padding(
                    raw_sources[up],
                    uid,
                    data_pad=use_dpad,
                    add_code_pad=(not is_program and uid == unit.id and s.code_pad_procs > 0),
                    const_pad=(use_dpad if want_cpad else 0),
                )
                p_out = os.path.join(pad_stage, up)
                with open(p_out, "w", encoding="latin-1") as f:
                    f.write(padded)
                extra_b[up] = p_out
            if is_program:
                drv_b = extra_b.pop(f"{unit.id}.PAS")
            else:
                drv_text_b = generate_match_driver(
                    unit, drv_routines,
                    globals_unit=s.globals_unit, rtl_units=s.rtl_units,
                    extra_data_pad=pad_bytes, overlay_deps=ovl_deps,
                    ref_globals_cpad=has_globals_cpad,
                )
                drv_b = os.path.join(dir_b, "MATCHDRV.PAS")
                with open(drv_b, "w", encoding="utf-8") as f:
                    f.write(drv_text_b)
            res_b = tc.compile(dir_b, drv_b, extra_files=extra_b, opts=opts,
                               need_ovr=need_ovr, collect_ovr=collect_ovr)
            if res_b.ok:
                if pad_bytes != s.data_pad or selective:
                    mode = "transitive-deps" if selective else "all-units"
                    pass_b_notes.append(f"Pass B Error 49 fallback succeeded with data_pad={pad_bytes} ({mode})")
                break
            if "Error 49" not in res_b.log and "Data segment too large" not in res_b.log:
                break
        if res_b is None or not res_b.ok:
            raise tptc.ToolError(f"Pass B (padded) compile failed for {unit.id}:\n{res_b.log if res_b else ''}")
    else:
        pass_b_notes = []
        res_a = tptc.CompileResult(
            ok=True,
            exe_path=tptc._ci_find(dir_a, f"{main_stem}.EXE"),
            map_path=tptc._ci_find(dir_a, f"{main_stem}.MAP"),
            ovr_path=tptc._ci_find(dir_a, f"{main_stem}.OVR"),
            log="",
        )
        res_b = tptc.CompileResult(
            ok=True,
            exe_path=tptc._ci_find(dir_b, f"{main_stem}.EXE"),
            map_path=tptc._ci_find(dir_b, f"{main_stem}.MAP"),
            ovr_path=tptc._ci_find(dir_b, f"{main_stem}.OVR"),
            log="",
        )

    orig_code, orig_relocs = target_ctx.unit_bytes(unit)
    cand_a_code, cand_a_relocs, map_a, para_a, stub_a, init_a = _extract_cand_unit(res_a, unit)
    cand_b_code, _cand_b_relocs, map_b, para_b, stub_b, init_b = _extract_cand_unit(res_b, unit)
    with open(res_a.exe_path, "rb") as f:
        cand_a_mz = tpimage.MZImage.parse(f.read())
    data_pub_shifts = _build_data_pub_shifts(map_a, map_b)

    # Locate routines in Pass A and Pass B maps.
    # TP 7.00 emits code offsets in the MAP for overlays; only translate via stub_to_code when
    # the MAP actually lists stub offsets (e.g. every public matches a stub offset and not a code offset).
    def _map_pub_offsets(mp: tpmap.MapFile, para: int, stub_to_code: dict[int, int]) -> dict[str, int]:
        seg_pubs = mp.publics_in_segment(para)
        if stub_to_code and seg_pubs:
            code_offs = set(stub_to_code.values())
            use_stubs = all(p.off in stub_to_code for p in seg_pubs) and not all(p.off in code_offs for p in seg_pubs)
            if use_stubs:
                return {p.symbol.upper(): stub_to_code[p.off] for p in seg_pubs}
        return {p.symbol.upper(): p.off for p in seg_pubs}

    pubs_a = _map_pub_offsets(map_a, para_a, stub_a)
    pubs_b = _map_pub_offsets(map_b, para_b, stub_b)
    init_sym = next((sym for sym in unit_syms if sym.is_init), None)
    if init_sym is not None:
        if is_program:
            if map_a.entry is not None:
                pubs_a[init_sym.name.upper()] = map_a.entry[1]
            if map_b.entry is not None:
                pubs_b[init_sym.name.upper()] = map_b.entry[1]
        else:
            if init_a is not None:
                pubs_a[init_sym.name.upper()] = init_a
            if init_b is not None:
                pubs_b[init_sym.name.upper()] = init_b
    ordered_a = sorted(pubs_a.items(), key=lambda kv: kv[1])
    ordered_b = sorted(pubs_b.items(), key=lambda kv: kv[1])
    next_a = {ordered_a[i][0]: (ordered_a[i + 1][1] if i + 1 < len(ordered_a) else len(cand_a_code))
              for i in range(len(ordered_a))}
    next_b = {ordered_b[i][0]: (ordered_b[i + 1][1] if i + 1 < len(ordered_b) else len(cand_b_code))
              for i in range(len(ordered_b))}

    results: list[RoutineMatchResult] = []
    prev_orig_end = 0
    prev_a_end = 0
    prev_b_end = 0

    for idx, sym in enumerate(unit_syms):
        sym_up = sym.name.upper()
        if sym.size > 0:
            orig_sz = sym.size
        elif idx + 1 < len(unit_syms):
            orig_sz = unit_syms[idx + 1].offset - sym.offset
        else:
            o_end = len(orig_code)
            while o_end > sym.offset and orig_code[o_end - 1] == 0:
                o_end -= 1
            orig_sz = o_end - sym.offset
        if routines_filter and sym_up not in routines_filter:
            prev_orig_end = sym.offset + orig_sz
            if sym_up in pubs_a:
                prev_a_end = pubs_a[sym_up] + orig_sz
            if sym_up in pubs_b:
                prev_b_end = pubs_b[sym_up] + orig_sz
            continue

        if sym_up in stub_names or (sym.is_init and directives["has_stub_init"]):
            results.append(
                RoutineMatchResult(
                    unit=unit.id, name=sym.name, orig_offset=sym.offset,
                    orig_size=orig_sz, cand_size=0, matched=False, is_stub=True,
                )
            )
            prev_orig_end = sym.offset + orig_sz
            if sym_up in pubs_a:
                prev_a_end = next_a.get(sym_up, pubs_a[sym_up])
            if sym_up in pubs_b:
                prev_b_end = next_b.get(sym_up, pubs_b[sym_up])
            continue

        if sym_up not in pubs_a or sym_up not in pubs_b:
            results.append(
                RoutineMatchResult(
                    unit=unit.id, name=sym.name, orig_offset=sym.offset,
                    orig_size=orig_sz, cand_size=0, matched=False,
                    diffs=[DiffItem(0, "opcode", f"routine {sym.name} missing from compiled .MAP (not in interface?)")],
                )
            )
            prev_orig_end = sym.offset + orig_sz
            continue

        a_off = pubs_a[sym_up]
        b_off = pubs_b[sym_up]
        # Candidate routine size: if the next symbol has a pre-entry literal pool, cap at next_off
        # or find the actual code end (trimming only if next routine's pool is separate).
        # When sym.size is explicitly recorded, slice to the exact routine boundary if within next_off.
        a_max = next_a[sym_up] - a_off
        b_max = next_b[sym_up] - b_off
        a_sz = orig_sz if (sym.size > 0 and orig_sz <= a_max) else a_max
        b_sz = orig_sz if (sym.size > 0 and orig_sz <= b_max) else b_max

        # Only check pre-entry pool when previous routine was also matched (non-stub) and contiguous
        check_pre = (idx == 0 and sym.offset > 0) or (
            idx > 0 and unit_syms[idx - 1].name.upper() not in stub_names
        )
        # Skip pre-entry pool check for the very first routine if Pass B inserted __exhume_pad_code right before it
        if idx == 0:
            # Find where __exhume_pad_code ends in Pass B so pool lengths remain aligned
            pad_b_off = pubs_b.get("__EXHUME_PAD_CODE")
            if pad_b_off is not None:
                # Distance from pad_b end to first routine entry = b_off - (a_off - prev_a_end)
                # Use the Pass A pre-entry length for Pass B relative to b_off.
                cand_b_pre = b_off - (a_off - prev_a_end)
            else:
                cand_b_pre = prev_b_end
        else:
            cand_b_pre = prev_b_end

        unit_file_base = (
            target_ctx.mz.header_size + unit.segment * 16
            if unit.kind in ("resident", "program") and unit.segment is not None
            else None
        )
        rm = compare_routine_two_pass(
            unit_id=unit.id,
            name=sym.name,
            orig_code=orig_code,
            orig_relocs=orig_relocs,
            orig_base=sym.offset,
            orig_size=orig_sz,
            cand_a_code=cand_a_code,
            cand_a_relocs=cand_a_relocs,
            cand_a_base=a_off,
            cand_a_size=a_sz,
            cand_b_code=cand_b_code,
            cand_b_base=b_off,
            cand_b_size=b_sz,
            map_a=map_a,
            target_ctx=target_ctx,
            orig_pre_start=prev_orig_end if check_pre else None,
            cand_a_pre_start=prev_a_end if check_pre else None,
            cand_b_pre_start=cand_b_pre if check_pre else None,
            cand_unit_para=para_a,
            orig_file_base=(unit_file_base + sym.offset) if unit_file_base is not None else None,
            map_b=map_b,
            cand_a_mz=cand_a_mz,
            data_pub_shifts=data_pub_shifts,
        )
        results.append(rm)
        prev_orig_end = sym.offset + orig_sz
        prev_a_end = a_off + a_sz
        prev_b_end = b_off + b_sz

    # Whole-unit coverage check when no stubs remain and no --routine filter was applied
    whole_ok = False
    whole_notes: list[str] = []
    if not routines_filter and not stub_names and not directives["has_stub_init"]:
        all_ok = bool(results) and all(r.matched for r in results)
        # Verify paragraph-padded segment length matches (ignoring trailing 0x00 padding up to 15 bytes)
        o_trim = len(orig_code)
        while o_trim > 0 and orig_code[o_trim - 1] == 0:
            o_trim -= 1
        a_trim = len(cand_a_code)
        while a_trim > 0 and cand_a_code[a_trim - 1] == 0:
            a_trim -= 1
        if all_ok and o_trim == a_trim:
            whole_ok = True
        elif all_ok:
            whole_notes.append(f"non-zero code length differs: orig={o_trim:#x} vs cand={a_trim:#x}")

    return UnitMatchResult(
        unit=unit.id,
        routines=results,
        whole_unit_matched=whole_ok,
        whole_unit_notes=whole_notes,
        pass_b_notes=pass_b_notes,
    )


# ---------------------------------------------------------------- CLI

def _parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="match.py",
        description="Match Turbo Pascal unit(s) against a target DOS binary (two-pass layout-padding proof).",
    )
    ap.add_argument("target", nargs="?", help="unit id or .PAS source path")
    ap.add_argument("--all", action="store_true", help="match every configured non-RTL unit with source")
    ap.add_argument("--routine", action="append", dest="routines", help="narrow to one or more routine names")
    ap.add_argument("--no-build", action="store_true", help="reuse previous Pass A / Pass B builds")
    ap.add_argument("--write", action="store_true", help="mark matched routines L2 in symbols.toml")
    ap.add_argument("--dis", dest="dis_target", help="disassemble original bytes for UNIT or UNIT:ROUTINE")
    ap.add_argument("-v", "--verbose", action="store_true", help="show detailed diffs on mismatch")
    return ap


def _resolve_unit_arg(units: list[tpmap.UnitEntry], arg: str) -> tpmap.UnitEntry:
    stem = os.path.splitext(os.path.basename(arg))[0].upper()
    for u in units:
        if u.id == arg.upper() or u.id == stem:
            return u
    raise tptc.ToolError(f"unit {arg!r} not found in units.toml")


def _cmd_dis(target_ctx: TargetContext, spec: str) -> int:
    uid, _, rname = spec.partition(":")
    unit = _resolve_unit_arg(target_ctx.units, uid)
    code, relocs = target_ctx.unit_bytes(unit)
    if rname:
        sym = target_ctx.sym_by_unit_name.get((unit.id, rname.upper()))
        if sym is None:
            print(f"tpmatch: routine {rname!r} not found in {unit.id}", file=sys.stderr)
            return 1
        end = sym.offset + sym.size if sym.size else len(code)
        buf = code[sym.offset:end]
        base = sym.offset
    else:
        buf = code
        base = 0
    for off, raw, text in tpx86.disassemble_lines(buf, base):
        rel = "  ; reloc" if any((off + i) in relocs for i in range(len(raw))) else ""
        print(f"  {unit.id}:{off:04X}  {raw.hex():<14s}  {text}{rel}")
    return 0


def main(cfg, argv: list[str]) -> int:
    if not argv:
        _parser().print_help()
        return 0
    args = _parser().parse_args(argv)
    s = tptc.Settings.from_config(cfg)
    tc = tptc.Toolchain(s)
    try:
        target_ctx = load_target_context(s)
    except (tptc.ToolError, tpimage.ImageError) as e:
        print(f"tpmatch: {e}", file=sys.stderr)
        return 1

    if args.dis_target:
        try:
            return _cmd_dis(target_ctx, args.dis_target)
        except tptc.ToolError as e:
            print(f"tpmatch: {e}", file=sys.stderr)
            return 1

    if args.all:
        selected = [
            u for u in target_ctx.units
            if u.kind in ("resident", "overlay", "program")
            and os.path.exists(os.path.join(s.src, u.source or f"{u.id}.PAS"))
        ]
    elif args.target:
        try:
            selected = [_resolve_unit_arg(target_ctx.units, args.target)]
        except tptc.ToolError as e:
            print(f"tpmatch: {e}", file=sys.stderr)
            return 1
    else:
        _parser().print_help()
        return 0

    rfilter = {r.upper() for r in args.routines} if args.routines else None
    all_ok = True
    updated = False

    for unit in selected:
        try:
            res = match_unit(tc, target_ctx, unit, routines_filter=rfilter, no_build=args.no_build)
        except (tptc.ToolError, tpimage.ImageError) as e:
            print(f"tpmatch: {unit.id}: {e}", file=sys.stderr)
            all_ok = False
            continue

        print(f"=== {res.unit} ({res.matched_count}/{res.non_stub_count} matched, "
              f"{res.matched_bytes}/{res.total_bytes} bytes) ===")
        for r in res.routines:
            if r.is_stub:
                print(f"  STUB   {r.name:<28s} ({r.orig_offset:04X}, {r.orig_size}B)")
                continue
            status = "MATCH " if r.matched else "DIFF  "
            extra = f" +{r.pool_bytes}B pool" if r.pool_bytes else ""
            if r.nested_matched:
                extra += f" ({r.nested_matched} nested)"
            print(f"  {status} {r.name:<28s} ({r.orig_offset:04X}, {r.orig_size}B{extra})")
            if not r.matched and args.verbose:
                for d in r.diffs[:20]:
                    print(f"      [{d.kind}] {d.detail}")
                    if d.orig_asm or d.cand_asm:
                        print(f"             orig: {d.orig_asm}")
                        print(f"             cand: {d.cand_asm}")
            if r.matched and args.write:
                sym = target_ctx.sym_by_unit_name.get((unit.id, r.name.upper()))
                if sym and sym.level != "L2":
                    sym.level = "L2"
                    updated = True
        if res.whole_unit_matched:
            print(f"WHOLE UNIT MATCHES ({res.unit})")
        elif res.whole_unit_notes:
            for note in res.whole_unit_notes:
                print(f"  NOTE: {note}")
        if not res.ok:
            all_ok = False

    if updated:
        tpmap.save_symbols(s.symbols_file, target_ctx.symbols)
        print(f"updated L2 levels in {s.symbols_file}")

    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.path.insert(0, os.path.join(EXHUME, "tools"))
    import config
    p, rest = config.pop_config(sys.argv[1:])
    sys.exit(main(config.load(p), rest))
