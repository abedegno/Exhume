"""Accept a matched Turbo Pascal unit into matched.txt and <build>/tp/accepted.json.

    python3 tools/merge.py UNIT [--no-build] [--allow-stubs] [--config PATH]

Dispatched from Exhume's `tools/merge.py` when `[toolchain] profile = "turbo-pascal"`.
Verifies the unit matches via `tpmatch.py`, records its source hash and routine/byte counts
in `<build>/tp/accepted.json`, updates `matched.txt`, and marks matched routines L2 in
`symbols.toml`.
"""
from __future__ import annotations

import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
EXHUME = os.path.normpath(os.path.join(HERE, "..", "..", ".."))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import tpimage
import tpmap
import tpmatch
import tptc


def _parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="merge.py",
        description="Accept a matched Turbo Pascal unit after verifying byte-exact routine matches.",
    )
    ap.add_argument("unit", help="unit id or .PAS source path")
    ap.add_argument("--no-build", action="store_true", help="verify existing Pass A/B build without recompiling")
    ap.add_argument("--allow-stubs", action="store_true",
                    help="allow accepting a partially decompiled unit while {@stub} routines remain")
    return ap


def merge_unit(
    tc: tptc.Toolchain,
    target_ctx: tpmatch.TargetContext,
    unit: tpmap.UnitEntry,
    *,
    no_build: bool = False,
    allow_stubs: bool = False,
) -> tuple[bool, tpmatch.UnitMatchResult, str]:
    """Run match verification and persist acceptance metadata if valid."""
    s = target_ctx.settings
    res = tpmatch.match_unit(tc, target_ctx, unit, no_build=no_build)
    has_stubs = any(r.is_stub for r in res.routines)
    if not res.ok:
        return False, res, f"{unit.id} did NOT match ({res.matched_count}/{res.non_stub_count} matched)"
    if has_stubs and not allow_stubs:
        n_stubs = sum(1 for r in res.routines if r.is_stub)
        return False, res, f"{unit.id} still has {n_stubs} {{@stub}} routine(s); pass --allow-stubs or finish unit"

    src_path = os.path.join(s.src, unit.source or f"{unit.id}.PAS")
    src_hash = tptc.unit_source_hash(src_path, [s.src])

    accepted_path = os.path.join(s.build, "tp", "accepted.json")
    os.makedirs(os.path.dirname(accepted_path), exist_ok=True)
    accepted = {}
    if os.path.exists(accepted_path):
        with open(accepted_path, encoding="utf-8") as f:
            accepted = json.load(f)
    accepted[unit.id] = {
        "kind": unit.kind,
        "source": unit.source or f"{unit.id}.PAS",
        "routines_matched": res.matched_count,
        "routines_total": len(res.routines),
        "bytes_matched": res.matched_bytes,
        "bytes_total": res.total_bytes,
        "whole_unit_matched": res.whole_unit_matched,
        "src_hash": src_hash,
    }
    with open(accepted_path, "w", encoding="utf-8") as f:
        json.dump(accepted, f, indent=2, sort_keys=True)

    existing: set[str] = set()
    if os.path.exists(s.matched):
        with open(s.matched, encoding="utf-8") as f:
            existing = {line.strip() for line in f if line.strip() and not line.startswith("#")}
    if unit.id not in existing:
        os.makedirs(os.path.dirname(os.path.abspath(s.matched)), exist_ok=True)
        with open(s.matched, "a", encoding="utf-8") as f:
            f.write(unit.id + "\n")

    changed = False
    for r in res.routines:
        if r.matched and not r.is_stub:
            sym = target_ctx.sym_by_unit_name.get((unit.id, r.name.upper()))
            if sym and sym.level != "L2":
                sym.level = "L2"
                changed = True
    if changed and s.symbols_file:
        tpmap.save_symbols(s.symbols_file, target_ctx.symbols)

    return True, res, (
        f"ACCEPTED {unit.id}: {res.matched_count}/{len(res.routines)} routines, "
        f"{res.matched_bytes} bytes (recorded in {os.path.relpath(s.matched, s.root)})"
    )


def main(cfg, argv: list[str]) -> int:
    if not argv:
        _parser().print_help()
        return 0
    args = _parser().parse_args(argv)
    s = tptc.Settings.from_config(cfg)
    tc = tptc.Toolchain(s)
    try:
        target_ctx = tpmatch.load_target_context(s)
        unit = tpmatch._resolve_unit_arg(target_ctx.units, args.unit)
        ok, _res, msg = merge_unit(
            tc, target_ctx, unit, no_build=args.no_build, allow_stubs=args.allow_stubs
        )
    except (tptc.ToolError, tpimage.ImageError) as e:
        print(f"tpmerge: {e}", file=sys.stderr)
        return 1
    print(msg)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.path.insert(0, os.path.join(EXHUME, "tools"))
    import config
    p, rest = config.pop_config(sys.argv[1:])
    sys.exit(main(config.load(p), rest))
