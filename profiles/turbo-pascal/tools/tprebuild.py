"""Full-program Turbo Pascal rebuild and exact binary comparison (EXE + optional FBOV OVR).

    python3 profiles/turbo-pascal/tools/tprebuild.py [--config PATH] [--no-build] [-v]

Compiles the real main program `src/<PROGRAM>.PAS` together with all project units (and
assembles any configured external `{$L}` `.ASM` modules with TASM), then compares:
  1. Rebuilt MZ load-module bytes against the target `.EXE` load module (respecting
     optional `[pascal.gate] known_diffs`).
  2. Rebuilt MZ relocation entries (as a sorted set of load-module offsets) against target.
  3. If the target has a separate or appended `FBOV` overlay stream, compares the rebuilt
     overlay file byte-for-byte as well.
"""
from __future__ import annotations

import argparse
import os
import sys
from dataclasses import dataclass, field

HERE = os.path.dirname(os.path.abspath(__file__))
EXHUME = os.path.normpath(os.path.join(HERE, "..", "..", ".."))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import tpimage
import tptc


@dataclass
class RebuildReport:
    ok: bool
    exe_diffs: list[tuple[int, int, int]] = field(default_factory=list)  # (img_off, orig_b, built_b)
    reloc_only_orig: list[int] = field(default_factory=list)
    reloc_only_built: list[int] = field(default_factory=list)
    ovr_diffs: list[tuple[int, int, int]] = field(default_factory=list)  # (file_off, orig_b, built_b)
    notes: list[str] = field(default_factory=list)
    rebuilt_exe: str | None = None
    rebuilt_ovr: str | None = None


def compare_binaries(
    orig_exe_raw: bytes,
    built_exe_raw: bytes,
    *,
    orig_ovr_raw: bytes | None = None,
    built_ovr_raw: bytes | None = None,
    known_diffs: dict[int, tuple[int, int]] | None = None,
) -> RebuildReport:
    """Compare rebuilt MZ load module, relocations, and optional FBOV overlay against originals."""
    known = known_diffs or {}
    o_mz = tpimage.MZImage.parse(orig_exe_raw)
    b_mz = tpimage.MZImage.parse(built_exe_raw)

    notes: list[str] = []
    exe_diffs: list[tuple[int, int, int]] = []
    if len(o_mz.image) != len(b_mz.image):
        notes.append(f"load module size differs: orig={len(o_mz.image):#x} vs rebuilt={len(b_mz.image):#x}")

    shared = min(len(o_mz.image), len(b_mz.image))
    for off in range(shared):
        ob, bb = o_mz.image[off], b_mz.image[off]
        if ob != bb:
            if off in known and known[off] == (ob, bb):
                continue
            exe_diffs.append((off, ob, bb))

    # Also verify known_diffs actually occurred as declared (stale known_diffs fail the check)
    for off, (exp_o, exp_b) in known.items():
        if off >= shared or (o_mz.image[off], b_mz.image[off]) != (exp_o, exp_b):
            notes.append(f"stale known_diff at {off:#x}: expected ({exp_o:#04x}, {exp_b:#04x})")

    o_rel_set = set(o_mz.relocs.keys())
    b_rel_set = set(b_mz.relocs.keys())
    rel_only_o = sorted(o_rel_set - b_rel_set)
    rel_only_b = sorted(b_rel_set - o_rel_set)

    ovr_diffs: list[tuple[int, int, int]] = []
    if orig_ovr_raw is not None:
        if built_ovr_raw is None:
            notes.append("original has an FBOV overlay file, but rebuild produced no .OVR")
        else:
            if len(orig_ovr_raw) != len(built_ovr_raw):
                notes.append(f"overlay size differs: orig={len(orig_ovr_raw):#x} vs rebuilt={len(built_ovr_raw):#x}")
            for off in range(min(len(orig_ovr_raw), len(built_ovr_raw))):
                if orig_ovr_raw[off] != built_ovr_raw[off]:
                    ovr_diffs.append((off, orig_ovr_raw[off], built_ovr_raw[off]))

    ok = (
        len(o_mz.image) == len(b_mz.image)
        and not exe_diffs
        and not rel_only_o
        and not rel_only_b
        and not ovr_diffs
        and not notes
    )
    return RebuildReport(
        ok=ok,
        exe_diffs=exe_diffs,
        reloc_only_orig=rel_only_o,
        reloc_only_built=rel_only_b,
        ovr_diffs=ovr_diffs,
        notes=notes,
    )


def rebuild_and_verify(tc: tptc.Toolchain, s: tptc.Settings, *, no_build: bool = False) -> RebuildReport:
    """Compile the full Turbo Pascal program and compare byte-for-byte against target binaries."""
    if not s.exe_path or not os.path.exists(s.exe_path):
        raise tptc.ToolError(f"target executable not found: {s.exe_path}")
    out_dir = os.path.join(s.build, "tp", "rebuild")
    main_pas = os.path.join(s.src, f"{s.program}.PAS")
    if not os.path.exists(main_pas):
        raise tptc.ToolError(f"main program source not found: {main_pas}")

    need_ovr = bool(s.ovr_path and os.path.exists(s.ovr_path))

    if not no_build:
        os.makedirs(out_dir, exist_ok=True)
        extra: dict[str, str] = {}
        # Assemble any external .ASM sources first
        for ext in s.external_objs:
            if ext.asm and os.path.exists(ext.asm):
                ok_a, obj_p, log_a = tc.assemble(os.path.join(out_dir, "obj"), ext.asm, opts=ext.opts)
                if not ok_a or not obj_p:
                    raise tptc.ToolError(f"TASM failed for {ext.asm}:\n{log_a}")
                extra[os.path.basename(obj_p).upper()] = obj_p
            elif ext.obj and os.path.exists(ext.obj):
                extra[os.path.basename(ext.obj).upper()] = ext.obj

        for fn in sorted(os.listdir(s.src)):
            up = fn.upper()
            full = os.path.join(s.src, fn)
            if os.path.isfile(full) and up.endswith((".PAS", ".INC", ".OBJ", ".TPU")) and len(os.path.splitext(up)[0]) <= 8:
                if up != f"{s.program}.PAS":
                    extra[up] = full

        res = tc.compile(out_dir, main_pas, extra_files=extra, opts=s.default_opts, need_ovr=need_ovr)
        if not res.ok or not res.exe_path:
            raise tptc.ToolError(f"full rebuild failed:\n{res.log}")
        built_exe = res.exe_path
        built_ovr = res.ovr_path
    else:
        built_exe = tptc._ci_find(out_dir, f"{s.program}.EXE")
        built_ovr = tptc._ci_find(out_dir, f"{s.program}.OVR")
        if not built_exe:
            raise tptc.ToolError(f"no existing rebuild at {out_dir}; run without --no-build")

    with open(s.exe_path, "rb") as f:
        orig_exe_raw = f.read()
    with open(built_exe, "rb") as f:
        built_exe_raw = f.read()
    orig_ovr_raw = None
    if need_ovr and s.ovr_path:
        with open(s.ovr_path, "rb") as f:
            orig_ovr_raw = f.read()
    built_ovr_raw = None
    if built_ovr and os.path.exists(built_ovr):
        with open(built_ovr, "rb") as f:
            built_ovr_raw = f.read()

    rep = compare_binaries(
        orig_exe_raw,
        built_exe_raw,
        orig_ovr_raw=orig_ovr_raw,
        built_ovr_raw=built_ovr_raw,
        known_diffs=s.known_diffs,
    )
    rep.rebuilt_exe = built_exe
    rep.rebuilt_ovr = built_ovr
    return rep


def main(cfg, argv: list[str]) -> int:
    ap = argparse.ArgumentParser(
        prog="tprebuild.py",
        description="Rebuild full Turbo Pascal program and compare byte-for-byte with original.",
    )
    ap.add_argument("--no-build", action="store_true", help="compare existing rebuild without recompiling")
    ap.add_argument("-v", "--verbose", action="store_true", help="print individual differing bytes")
    args = ap.parse_args(argv)
    s = tptc.Settings.from_config(cfg)
    tc = tptc.Toolchain(s)
    try:
        rep = rebuild_and_verify(tc, s, no_build=args.no_build)
    except (tptc.ToolError, tpimage.ImageError) as e:
        print(f"tprebuild: {e}", file=sys.stderr)
        return 1

    if rep.ok:
        msg = f"EXACT REBUILD MATCHES: {rep.rebuilt_exe}"
        if rep.rebuilt_ovr:
            msg += f" + {rep.rebuilt_ovr}"
        print(msg)
        return 0

    print("REBUILD DIFFERS:")
    for note in rep.notes:
        print(f"  NOTE: {note}")
    if rep.exe_diffs:
        print(f"  EXE load-module diffs: {len(rep.exe_diffs)} bytes")
        if args.verbose:
            for off, ob, bb in rep.exe_diffs[:30]:
                print(f"    +{off:06X}: orig={ob:02X} rebuilt={bb:02X}")
    if rep.reloc_only_orig or rep.reloc_only_built:
        print(f"  MZ reloc diffs: {len(rep.reloc_only_orig)} only in orig, {len(rep.reloc_only_built)} only in rebuilt")
    if rep.ovr_diffs:
        print(f"  OVR diffs: {len(rep.ovr_diffs)} bytes")
        if args.verbose:
            for off, ob, bb in rep.ovr_diffs[:30]:
                print(f"    +{off:06X}: orig={ob:02X} rebuilt={bb:02X}")
    return 1


if __name__ == "__main__":
    sys.path.insert(0, os.path.join(EXHUME, "tools"))
    import config
    p, rest = config.pop_config(sys.argv[1:])
    sys.exit(main(config.load(p), rest))
