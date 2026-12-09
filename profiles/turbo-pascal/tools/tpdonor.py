#!/usr/bin/env python3
"""Match a Turbo Pascal binary's units & routines against ancestor Pascal source trees.

Indexes one or more donor Pascal source directories (extracting per-unit compiler
directives, procedures/functions with line ranges, and distinctive string literals)
and maps each resident/overlay unit (and optionally each symbol in re/symbols.toml)
in a target MZ+FBOV binary to its closest donor units and routines.
"""
from __future__ import annotations

import argparse
import glob
import json
import math
import os
import re
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from typing import Iterable

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import tpimage
import tpmap

LIT_RE = re.compile(r"'((?:''|[^'\r\n])*)'")
DIR_RE = re.compile(r"\{\$([A-Za-z][+-](?:,[A-Za-z][+-])*)\}")
PROC_RE = re.compile(
    r"^\s*(procedure|function)\s+([A-Za-z_][A-Za-z0-9_]*)\s*([^;\r\n]*);",
    re.IGNORECASE,
)


@dataclass
class DonorRoutine:
    donor: str
    rel_path: str
    unit_name: str
    kind: str
    name: str
    signature: str
    start_line: int
    end_line: int
    literals: set[str] = field(default_factory=set)


@dataclass
class DonorFile:
    donor: str
    rel_path: str
    unit_name: str
    directives: list[str] = field(default_factory=list)
    literals: set[str] = field(default_factory=set)
    routines: list[DonorRoutine] = field(default_factory=list)


def _norm_lit(s: str) -> str:
    return s.strip()


def _source_literals(source: str) -> set[str]:
    literals = (_norm_lit(m.group(1).replace("''", "'")) for m in LIT_RE.finditer(source))
    return {literal for literal in literals if len(literal) <= 80 and _is_useful_lit(literal)}


def _is_useful_lit(s: str) -> bool:
    s = s.strip()
    if len(s) < 6:
        return False
    # Filter out pure punctuation/box-drawing/spaces
    alnum = sum(1 for c in s if c.isalnum())
    return alnum >= 4


def extract_pascal_strings(data: bytes, min_len: int = 6) -> set[str]:
    """Extract Turbo Pascal length-prefixed printable ASCII strings from code bytes."""
    out: set[str] = set()
    n = len(data)
    i = 0
    while i < n - 2:
        length = data[i]
        if min_len <= length <= 80 and i + 1 + length <= n:
            chunk = data[i + 1 : i + 1 + length]
            if all(32 <= b < 127 for b in chunk):
                s = _norm_lit(chunk.decode("ascii"))
                if _is_useful_lit(s):
                    out.add(s)
                i += 1 + length
                continue
        i += 1
    return out


def parse_donor_file(donor: str, root: str, path: str) -> DonorFile:
    with open(path, encoding="latin-1") as source:
        raw = source.read()
    rel = os.path.relpath(path, root)
    unit_name = os.path.splitext(os.path.basename(path))[0].upper()
    lines = raw.splitlines()
    directives: list[str] = []
    for ln in lines[:40]:
        for m in DIR_RE.finditer(ln):
            directives.append(m.group(1))

    file_lits = _source_literals(raw)

    # Locate implementation section if this is a unit
    impl_line = 0
    for idx, ln in enumerate(lines):
        if re.match(r"^\s*implementation\b", ln, re.IGNORECASE):
            impl_line = idx + 1
            break

    # Collect routine headers in implementation (or whole file for program/include)
    headers: list[tuple[int, str, str, str]] = []
    for idx in range(impl_line, len(lines)):
        ln = lines[idx]
        m = PROC_RE.match(ln)
        if m:
            # Skip forward/external declarations
            tail = ln[m.end() :].lower()
            if "forward" in tail or "external" in tail:
                continue
            kind, name, params = m.group(1).lower(), m.group(2), m.group(3).strip()
            sig = f"{kind} {name}{params};"
            headers.append((idx + 1, kind, name, sig))

    routines: list[DonorRoutine] = []
    for i, (start_ln, kind, name, sig) in enumerate(headers):
        end_ln = (headers[i + 1][0] - 1) if i + 1 < len(headers) else len(lines)
        body = "\n".join(lines[start_ln - 1 : end_ln])
        rlits = _source_literals(body)
        routines.append(
            DonorRoutine(
                donor=donor,
                rel_path=rel,
                unit_name=unit_name,
                kind=kind,
                name=name,
                signature=sig,
                start_line=start_ln,
                end_line=end_ln,
                literals=rlits,
            )
        )

    return DonorFile(
        donor=donor,
        rel_path=rel,
        unit_name=unit_name,
        directives=directives,
        literals=file_lits,
        routines=routines,
    )


class DonorCorpus:
    def __init__(self, donors: list[tuple[str, str]]) -> None:
        self.files: list[DonorFile] = []
        self.lit_to_files: dict[str, list[DonorFile]] = defaultdict(list)
        self.lit_to_routines: dict[str, list[DonorRoutine]] = defaultdict(list)
        self.donor_dirs = dict(donors)

        for label, root in donors:
            if not os.path.isdir(root):
                continue
            paths = sorted(
                set(
                    glob.glob(os.path.join(root, "**", "*.[pP][aA][sS]"), recursive=True)
                    + glob.glob(os.path.join(root, "**", "*.[iI][nN][cC]"), recursive=True)
                )
            )
            for p in paths:
                df = parse_donor_file(label, root, p)
                self.files.append(df)
                for lit in df.literals:
                    self.lit_to_files[lit].append(df)
                for rt in df.routines:
                    for lit in rt.literals:
                        self.lit_to_routines[lit].append(rt)

        self.total_files = max(1, len(self.files))
        self.total_routines = max(1, sum(len(f.routines) for f in self.files))

    def match_files(self, lits: set[str], top: int = 5) -> list[dict]:
        scores: dict[tuple[str, str], float] = defaultdict(float)
        hits: dict[tuple[str, str], list[str]] = defaultdict(list)
        meta: dict[tuple[str, str], DonorFile] = {}
        for lit in sorted(lits):
            dfs = self.lit_to_files.get(lit)
            if not dfs or len(dfs) > 25:
                continue
            idf = math.log((self.total_files + 1) / (len(dfs) + 1)) + 1.0
            w = idf * min(len(lit), 32) / 8.0
            for df in dfs:
                key = (df.donor, df.rel_path)
                scores[key] += w
                hits[key].append(lit)
                meta[key] = df
        ranked = sorted(scores.items(), key=lambda kv: (-kv[1], -len(hits[kv[0]])))[:top]
        out = []
        for key, sc in ranked:
            df = meta[key]
            sample = sorted(hits[key], key=lambda s: -len(s))[:5]
            out.append(
                {
                    "donor": df.donor,
                    "rel_path": df.rel_path,
                    "unit_name": df.unit_name,
                    "score": round(sc, 2),
                    "hits": len(hits[key]),
                    "directives": df.directives[:4],
                    "sample_literals": sample,
                }
            )
        return out

    def match_routines(self, lits: set[str], top: int = 8) -> list[dict]:
        scores: dict[tuple[str, str, str, int], float] = defaultdict(float)
        hits: dict[tuple[str, str, str, int], list[str]] = defaultdict(list)
        meta: dict[tuple[str, str, str, int], DonorRoutine] = {}
        for lit in sorted(lits):
            rts = self.lit_to_routines.get(lit)
            if not rts or len(rts) > 25:
                continue
            idf = math.log((self.total_routines + 1) / (len(rts) + 1)) + 1.0
            w = idf * min(len(lit), 32) / 8.0
            for rt in rts:
                key = (rt.donor, rt.rel_path, rt.name, rt.start_line)
                scores[key] += w
                hits[key].append(lit)
                meta[key] = rt
        ranked = sorted(scores.items(), key=lambda kv: (-kv[1], -len(hits[kv[0]])))[:top]
        out = []
        for key, sc in ranked:
            rt = meta[key]
            sample = sorted(hits[key], key=lambda s: -len(s))[:4]
            out.append(
                {
                    "donor": rt.donor,
                    "rel_path": rt.rel_path,
                    "unit_name": rt.unit_name,
                    "name": rt.name,
                    "signature": rt.signature,
                    "start_line": rt.start_line,
                    "end_line": rt.end_line,
                    "score": round(sc, 2),
                    "hits": len(hits[key]),
                    "sample_literals": sample,
                }
            )
        return out

    def directive_summary(self) -> dict[str, list[tuple[str, int]]]:
        by_donor: dict[str, Counter] = defaultdict(Counter)
        for df in self.files:
            for d in df.directives:
                by_donor[df.donor][d] += 1
        return {k: c.most_common(8) for k, c in by_donor.items()}


def analyze_binary(
    exe_path: str,
    ovr_path: str | None,
    corpus: DonorCorpus,
    units_path: str | None = None,
    program_name: str = "MAIN",
    top_files: int = 4,
    top_routines: int = 8,
) -> dict:
    with open(exe_path, "rb") as exe:
        exe_bytes = exe.read()
    ovr_bytes = None
    if ovr_path and os.path.exists(ovr_path):
        with open(ovr_path, "rb") as ovr:
            ovr_bytes = ovr.read()
    mz = tpimage.MZImage.parse(exe_bytes)
    info = tpimage.inspect_tp(exe_bytes, ovr_bytes)

    if units_path and os.path.exists(units_path):
        units = tpmap.load_units(units_path)
    else:
        units, _, _ = tpmap.bootstrap_registries(exe_bytes, ovr_bytes, program_name=program_name)

    ovl_by_idx = {o["overlay"]: o for o in info.get("overlays", [])}

    unit_reports = []
    for u in units:
        if u.kind == "rtl":
            continue
        if u.kind == "overlay":
            ov = ovl_by_idx.get(u.overlay_index)
            if not ov or ovr_bytes is None:
                continue
            code = ovr_bytes[ov["file_offset"] : ov["file_offset"] + ov["code_size"]]
            entries = ov.get("entry_count", 0)
        else:
            start = u.segment * 16
            end = min(len(mz.image), start + u.size)
            code = mz.image[start:end]
            entries = 0
        lits = extract_pascal_strings(code)
        fmatches = corpus.match_files(lits, top=top_files)
        rmatches = corpus.match_routines(lits, top=top_routines) if lits else []
        suggested = fmatches[0]["unit_name"][:8] if (fmatches and fmatches[0]["hits"] >= 3) else ""
        unit_reports.append(
            {
                "id": u.id,
                "kind": u.kind,
                "segment": u.segment,
                "overlay_index": u.overlay_index,
                "size": len(code),
                "entries": entries,
                "literal_count": len(lits),
                "suggested_name": suggested,
                "file_matches": fmatches,
                "routine_matches": rmatches,
            }
        )

    return {
        "exe": exe_path,
        "ovr": ovr_path,
        "dgroup_para": info.get("dgroup_para_guess"),
        "donors": corpus.donor_dirs,
        "donor_file_count": len(corpus.files),
        "directive_summary": corpus.directive_summary(),
        "units": unit_reports,
    }


def render_markdown(report: dict, title: str) -> str:
    lines: list[str] = [f"# {title} — Lineage Donor Map", ""]
    lines.append("## Donor Source Corpus")
    for lbl, d in report["donors"].items():
        dirs = report["directive_summary"].get(lbl, [])
        dir_s = ", ".join(f"`{{${k}}}` ({v})" for k, v in dirs[:5])
        lines.append(f"- **{lbl}**: `{d}` — top directives: {dir_s or 'none'}")
    lines.append("")

    for kind_label, kinds in [("Resident & Main Program Units", ("program", "resident")), ("FBOV Overlay Units", ("overlay",))]:
        subset = [u for u in report["units"] if u["kind"] in kinds]
        if not subset:
            continue
        matched = sum(1 for u in subset if u["file_matches"])
        lines.append(f"## {kind_label} ({matched}/{len(subset)} with donor hits)")
        lines.append("")
        lines.append("| Unit | Size | Strs | Suggested | Top Donor Units (hits / score) |")
        lines.append("|------|-----:|-----:|-----------|--------------------------------|")
        for u in subset:
            top_s = ", ".join(
                f"`{m['donor']}:{m['rel_path']}` ({m['hits']} / {m['score']})"
                for m in u["file_matches"][:3]
            )
            lines.append(
                f"| `{u['id']}` | {u['size']:,} | {u['literal_count']} | `{u['suggested_name'] or '—'}` | {top_s or '—'} |"
            )
        lines.append("")

    lines.append("## Top Routine Anchors (for Direct Drop-In & Diff)")
    lines.append("")
    for u in report["units"]:
        good_rts = [r for r in u["routine_matches"] if r["hits"] >= 2]
        if not good_rts:
            continue
        lines.append(f"### `{u['id']}` ({u['kind']}, {u['size']:,} B) → suggested `{u['suggested_name'] or u['id']}`")
        for r in good_rts[:6]:
            samp = "; ".join(f"`{s[:36]}`" for s in r["sample_literals"][:2])
            lines.append(
                f"- `{r['donor']}:{r['rel_path']}:L{r['start_line']}-{r['end_line']}` "
                f"**`{r['name']}`** ({r['hits']} hits) — {samp}"
            )
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Match a TP binary against ancestor Pascal source trees.")
    ap.add_argument("--exe", required=True, help="Path to original .EXE")
    ap.add_argument("--ovr", default=None, help="Path to original .OVR (if any)")
    ap.add_argument("--units", default=None, help="Optional existing re/units.toml")
    ap.add_argument("--program", default="MAIN", help="Program unit name")
    ap.add_argument("--title", default=None, help="Markdown title")
    ap.add_argument("--donor", action="append", required=True, help="Donor tree as label=/path/to/src")
    ap.add_argument("--out-md", default=None, help="Write Markdown report")
    ap.add_argument("--out-json", default=None, help="Write JSON report")
    args = ap.parse_args(argv)

    donors: list[tuple[str, str]] = []
    for spec in args.donor:
        if "=" not in spec:
            ap.error(f"--donor must be label=path, got: {spec}")
        lbl, path = spec.split("=", 1)
        donors.append((lbl.strip(), os.path.abspath(path.strip())))

    corpus = DonorCorpus(donors)
    report = analyze_binary(
        exe_path=os.path.abspath(args.exe),
        ovr_path=os.path.abspath(args.ovr) if args.ovr else None,
        corpus=corpus,
        units_path=os.path.abspath(args.units) if args.units else None,
        program_name=args.program,
    )

    if args.out_json:
        os.makedirs(os.path.dirname(os.path.abspath(args.out_json)), exist_ok=True)
        open(args.out_json, "w").write(json.dumps(report, indent=2) + "\n")

    md = render_markdown(report, args.title or args.program)
    if args.out_md:
        os.makedirs(os.path.dirname(os.path.abspath(args.out_md)), exist_ok=True)
        open(args.out_md, "w").write(md)
    else:
        print(md[:4000])

    n_units = len(report["units"])
    n_hits = sum(1 for u in report["units"] if u["file_matches"])
    print(f"tpdonor: indexed {report['donor_file_count']} donor files -> matched {n_hits}/{n_units} target units")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
