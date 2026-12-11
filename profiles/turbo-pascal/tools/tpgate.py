"""The whole-project proof gate for Turbo Pascal DOS binaries (profile: turbo-pascal).

    python3 tools/gate.py check [--all] [--fast] [--no-build] [--unit NAME ...]
                                [--include-wip] [--fail-test] [--exact] [-v]
    (Dispatched from Exhume's `tools/gate.py` for `check` and `exact`.)

1. Hashes each configured unit's `.PAS` source (with any `{$I ...}` includes) plus
   `exhume.toml` and `profile.toml`, skipping unchanged passing units unless `--all`.
2. Runs two-pass layout-padding verification (`tpmatch.py`) on every non-RTL unit with source.
3. With `--fail-test`, mutates 1 non-relocated opcode byte inside the first matched routine
   in a temporary copy of the target binary and proves `tpmatch` catches the mutation.
4. When `--exact` or `[pascal.gate] exact_rebuild = true` is set, runs `tprebuild.py` to
   prove byte-identical full-program `.EXE` (+ `.OVR`) reconstruction.
5. Prints a summary coverage table (units, matched routines, matched bytes).
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import copy
import hashlib
import json
import os
import re
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
EXHUME = os.path.normpath(os.path.join(HERE, "..", "..", ".."))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import tpimage
import tpmap
import tpmatch
import tprebuild
import tptc


def run_fail_test(
    tc: tptc.Toolchain,
    target_ctx: tpmatch.TargetContext,
    unit: tpmap.UnitEntry,
    routine_name: str,
) -> tuple[bool, str]:
    """Mutate 1 opcode byte of a matched routine in an in-memory target copy and prove tpmatch catches it."""
    sym = target_ctx.sym_by_unit_name.get((unit.id, routine_name.upper()))
    if sym is None:
        return False, f"routine {routine_name} not found in {unit.id}"

    mut_ctx = copy.copy(target_ctx)
    if unit.kind == "overlay":
        ovls = [copy.copy(o) for o in target_ctx.overlays]
        ovl = ovls[unit.overlay_index]
        buf = bytearray(ovl.code)
        if sym.offset >= len(buf):
            return False, f"{unit.id}.{routine_name} offset out of range"
        buf[sym.offset] ^= 0xFF
        ovl.code = bytes(buf)
        mut_ctx.overlays = ovls
    else:
        img = bytearray(target_ctx.mz.image)
        pos = unit.segment * 16 + sym.offset
        if pos >= len(img):
            return False, f"{unit.id}.{routine_name} offset out of range"
        img[pos] ^= 0xFF
        mut_mz = copy.copy(target_ctx.mz)
        mut_mz.image = bytes(img)
        mut_ctx.mz = mut_mz

    res = tpmatch.match_unit(tc, mut_ctx, unit, routines_filter={routine_name.upper()}, no_build=True)
    if res.ok:
        return False, f"mutation of {unit.id}.{routine_name}+0 was NOT detected!"
    return True, f"mutated {unit.id}.{routine_name}+0 -> detected (DIFF)"


def _parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="gate.py check",
        description="The whole-project gate for a Turbo Pascal DOS binary.",
    )
    ap.add_argument("--all", action="store_true", help="force fresh two-pass compile of every unit")
    ap.add_argument("--fast", action="store_true", help="verify cached/changed units only (skip exact rebuild)")
    ap.add_argument("--no-build", action="store_true", help="verify existing Pass A/B builds without recompiling")
    ap.add_argument("--unit", action="append", dest="units", help="gate only the named unit(s)")
    ap.add_argument("--include-wip", action="store_true", help="also gate units marked wip = true")
    ap.add_argument("--fail-test", action="store_true", help="mutate 1 opcode byte in a matched routine to prove comparator")
    ap.add_argument("--exact", action="store_true", help="also run full-program byte-identical rebuild check")
    ap.add_argument("-j", "--jobs", type=int, default=1,
                    help="number of parallel unit workers (default: 1; 0 = auto up to 8)")
    ap.add_argument("-v", "--verbose", action="store_true", help="show diffs on mismatch")
    return ap


def run_gate(
    tc: tptc.Toolchain,
    s: tptc.Settings,
    args,
) -> int:
    t0 = time.time()
    try:
        tc.verify_lock()
        target_ctx = tpmatch.load_target_context(s)
    except (tptc.ToolError, tpimage.ImageError) as e:
        print(f"tpgate: {e}", file=sys.stderr)
        return 1

    sym_units = {sym.unit.upper() for sym in target_ctx.symbols}
    candidates = [
        u for u in target_ctx.units
        if (u.kind in ("resident", "overlay") or (u.kind == "program" and u.id in sym_units))
        and os.path.exists(os.path.join(s.src, u.source or f"{u.id}.PAS"))
    ]
    def _is_callee_stub_only(u: tpmap.UnitEntry) -> bool:
        p = os.path.join(s.src, u.source or f"{u.id}.PAS")
        with open(p, encoding="latin-1") as f:
            txt = f.read()
        m_impl = re.search(r"^\s*implementation\b", txt, re.I | re.M)
        if not m_impl:
            return False
        impl = txt[m_impl.end():]
        procs = re.findall(r"^\s*(?:\{@stub\}\s*)?(?:procedure|function)\s+\w+", impl, re.I | re.M)
        stubs = re.findall(r"^\s*\{@stub\}\s*(?:procedure|function)\s+\w+", impl, re.I | re.M)
        if procs and len(procs) == len(stubs):
            return True
        if not procs and "{@stub_init}" in impl.lower():
            return True
        return False

    if args.units:
        wanted = {u.upper() for u in args.units}
        selected = [u for u in candidates if u.id in wanted]
        missing = wanted - {u.id for u in selected}
        if missing:
            print(f"tpgate: unknown or missing-source unit(s): {', '.join(sorted(missing))}", file=sys.stderr)
            return 1
    else:
        selected = [
            u for u in candidates
            if args.include_wip or (not u.wip and not _is_callee_stub_only(u))
        ]

    if not selected:
        print("tpgate: no Turbo Pascal units with source files found to gate", file=sys.stderr)
        return 1

    state_path = os.path.join(s.build, "tp", "gate_state.json")
    os.makedirs(os.path.dirname(state_path), exist_ok=True)
    state = {}
    if os.path.exists(state_path):
        with open(state_path, encoding="utf-8") as f:
            state = json.load(f)
    meta_key = f"{s.config_sha256}:{s.profile_sha256}"
    if s.toolchain_lock:
        with open(s.toolchain_lock, "rb") as stream:
            meta_key += ":" + hashlib.sha256(stream.read()).hexdigest()

    failures = 0
    total_routines = 0
    matched_routines = 0
    total_bytes = 0
    matched_bytes = 0
    first_matched: tuple[tpmap.UnitEntry, str] | None = None

    jobs = getattr(args, "jobs", 1)
    if jobs <= 0:
        jobs = max(1, min((os.cpu_count() or 2) - 2, 8))

    work_plan: list[tuple[tpmap.UnitEntry, str, dict | None]] = []
    to_compile: list[tuple[int, tpmap.UnitEntry]] = []
    for idx, unit in enumerate(selected):
        src_path = os.path.join(s.src, unit.source or f"{unit.id}.PAS")
        shash = tptc.unit_source_hash(src_path, [s.src])
        cached = state.get(unit.id)
        use_cache = (
            not args.all
            and not args.fail_test
            and cached is not None
            and cached.get("meta") == meta_key
            and cached.get("src_hash") == shash
            and cached.get("ok") is True
        )
        work_plan.append((unit, shash, cached if use_cache else None))
        if not use_cache:
            to_compile.append((idx, unit))

    def _run_one(unit: tpmap.UnitEntry):
        try:
            return ("ok", tpmatch.match_unit(tc, target_ctx, unit, no_build=args.no_build))
        except (tptc.ToolError, tpimage.ImageError) as e:
            return ("err", str(e))

    compiled_results: dict[int, tuple[str, object]] = {}
    if jobs > 1 and len(to_compile) > 1:
        pool = ThreadPoolExecutor(max_workers=jobs)
        try:
            futs = {pool.submit(_run_one, u): idx for idx, u in to_compile}
            for fut, idx in futs.items():
                compiled_results[idx] = fut.result()
        except KeyboardInterrupt:
            pool.shutdown(wait=False, cancel_futures=True)
            raise
        else:
            pool.shutdown(wait=True)
    else:
        for idx, u in to_compile:
            compiled_results[idx] = _run_one(u)

    for idx, (unit, shash, cached) in enumerate(work_plan):
        if cached is not None:
            total_routines += cached["routines_total"]
            matched_routines += cached["routines_matched"]
            total_bytes += cached["bytes_total"]
            matched_bytes += cached["bytes_matched"]
            print(f"  CACHED {unit.id:<12s} {cached['routines_matched']:3d}/{cached['routines_total']:<3d} routines  "
                  f"{cached['bytes_matched']:6d}/{cached['bytes_total']:<6d} bytes")
            continue

        status, payload = compiled_results[idx]
        if status == "err":
            print(f"  ERROR  {unit.id:<12s} {payload}")
            failures += 1
            continue

        res = payload
        total_routines += len(res.routines)
        matched_routines += res.matched_count
        total_bytes += res.total_bytes
        matched_bytes += res.matched_bytes
        tag = "PASS  " if res.ok else "FAIL  "
        print(f"  {tag} {unit.id:<12s} {res.matched_count:3d}/{len(res.routines):<3d} routines  "
              f"{res.matched_bytes:6d}/{res.total_bytes:<6d} bytes")

        if not res.ok:
            failures += 1
            if args.verbose:
                for r in res.routines:
                    if not r.matched and not r.is_stub:
                        for d in r.diffs[:10]:
                            print(f"         {r.name}: [{d.kind}] {d.detail}")
        else:
            if first_matched is None:
                m_r = next((r for r in res.routines if r.matched and not r.is_stub), None)
                if m_r is not None:
                    first_matched = (unit, m_r.name)
            state[unit.id] = {
                "meta": meta_key,
                "src_hash": shash,
                "ok": True,
                "routines_matched": res.matched_count,
                "routines_total": len(res.routines),
                "bytes_matched": res.matched_bytes,
                "bytes_total": res.total_bytes,
            }

    with open(state_path, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2, sort_keys=True)

    if args.fail_test:
        if first_matched is None:
            print("tpgate: --fail-test requires at least one freshly matched routine (pass --all)", file=sys.stderr)
            return 1
        ft_ok, ft_msg = run_fail_test(tc, target_ctx, first_matched[0], first_matched[1])
        print(f"  FAIL-TEST: {ft_msg}")
        if not ft_ok:
            failures += 1

    if (args.exact or s.exact_rebuild) and not args.fast and failures == 0:
        try:
            rep = tprebuild.rebuild_and_verify(tc, s, no_build=args.no_build)
        except (tptc.ToolError, tpimage.ImageError) as e:
            print(f"  EXACT REBUILD ERROR: {e}")
            failures += 1
        else:
            if rep.ok:
                print(f"  EXACT REBUILD: PASS ({rep.rebuilt_exe})")
            else:
                print(f"  EXACT REBUILD: FAIL ({len(rep.exe_diffs)} EXE diffs, {len(rep.ovr_diffs)} OVR diffs)")
                failures += 1

    pct = (100.0 * matched_bytes / total_bytes) if total_bytes else 0.0
    dt = time.time() - t0
    print(f"gate: {len(selected)} unit(s), {matched_routines}/{total_routines} routines, "
          f"{matched_bytes}/{total_bytes} bytes ({pct:.1f}%) in {dt:.2f}s — "
          + ("PASS" if failures == 0 else f"FAIL ({failures})"))
    return 0 if failures == 0 else 1


def main(cfg, argv: list[str], cfg_path: str | None = None) -> int:
    _ = cfg_path
    args = _parser().parse_args(argv)
    s = tptc.Settings.from_config(cfg)
    tc = tptc.Toolchain(s)
    return run_gate(tc, s, args)


if __name__ == "__main__":
    sys.path.insert(0, os.path.join(EXHUME, "tools"))
    import config
    p, rest = config.pop_config(sys.argv[1:])
    sys.exit(main(config.load(p), rest, p))
