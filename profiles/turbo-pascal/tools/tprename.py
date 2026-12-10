"""Safe CP437/CRLF-preserving Pascal symbol & global renamer and placeholder auditor.

    python3 profiles/turbo-pascal/tools/tprename.py audit [--config PATH]
    python3 profiles/turbo-pascal/tools/tprename.py apply MAP.tsv [--config PATH] [--dry-run] [--write-docs]

Capabilities:
  1. Lexer-aware Pascal token replacement: skips `'...'` string literals and `{...}` /
     `(*...*)` comments while matching identifiers case-insensitively.
  2. Preserves exact CP437 (`latin-1`) bytes and per-line CRLF/LF/CR endings (never uses
     `str.splitlines()`, which breaks on CP437 0x85 and control characters).
  3. Wraps only lines modified by the rename that exceed Turbo Pascal's 127-character
     line limit, and refuses to split inside `asm ... end` blocks (reporting them instead).
  4. Honors `kind` (`fn` vs `global`) and `unit` scope in TOML registries, and checks
     target identifiers against Pascal keywords, registries, and every identifier already
     present in `src/*.{PAS,INC}`.
  5. Stages modified files into sibling temporary files and commits via `os.replace`,
     auto-promoting renamed implicit `dsXXXX` globals into `re/dseg.toml`.
"""
from __future__ import annotations

import argparse
import os
import re
import sys
import tempfile
import tomllib
from dataclasses import dataclass

HERE = os.path.dirname(os.path.abspath(__file__))
EXHUME = os.path.normpath(os.path.join(HERE, "..", "..", ".."))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import tpmap
import tptc

GENERIC_FN_RE = re.compile(r"(_fn_[0-9A-Fa-f]{4}|^(?:ovl|res)\d+_fn_|^sub_[0-9A-Fa-f]{4})", re.I)
GENERIC_GL_RE = re.compile(r"^(?:g_[0-9A-Fa-f]{4}|ds[0-9A-Fa-f]{4}|unk_[0-9A-Fa-f]{4})$", re.I)
SRC_GENERIC_FN_RE = re.compile(r"\b[A-Za-z0-9_]*_fn_[0-9A-Fa-f]{4}\b")
SRC_GENERIC_GL_RE = re.compile(r"\b(?:g_[0-9A-Fa-f]{4}|ds[0-9A-Fa-f]{4})\b", re.I)
IMPLICIT_DS_RE = re.compile(r"^ds([0-9A-Fa-f]{4})$", re.I)
IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_LINE_SPLIT_RE = re.compile(r"(\r\n|\r|\n)")

PASCAL_KEYWORDS = frozenset({
    "and", "array", "asm", "begin", "case", "const", "constructor", "destructor",
    "div", "do", "downto", "else", "end", "exports", "file", "for", "function",
    "goto", "if", "implementation", "in", "inherited", "inline", "interface",
    "label", "library", "mod", "nil", "not", "object", "of", "or", "packed",
    "procedure", "program", "record", "repeat", "set", "shl", "shr", "string",
    "then", "to", "type", "unit", "until", "uses", "var", "while", "with", "xor",
})

TP7_MAX_LINE_LEN = 127


@dataclass
class RenameEntry:
    kind: str       # "fn" or "global"
    unit: str       # unit ID or "" for global / all units
    old: str
    new: str
    source: str = ""
    note: str = ""


@dataclass
class AuditReport:
    generic_symbols: list[tuple[str, str]]      # (unit, name)
    generic_globals: list[tuple[int, str]]      # (offset, name)
    source_hits: list[tuple[str, int, str]]     # (filename, lineno, token)

    @property
    def clean(self) -> bool:
        return not self.generic_symbols and not self.generic_globals and not self.source_hits


def _split_lines_preserving_eols(text: str) -> list[tuple[str, str]]:
    """Split text into `(line_body, eol)` pairs using only ASCII CR/LF, preserving CP437 bytes."""
    if not text:
        return []
    parts = _LINE_SPLIT_RE.split(text)
    out: list[tuple[str, str]] = []
    i = 0
    while i < len(parts):
        body = parts[i]
        eol = parts[i + 1] if i + 1 < len(parts) else ""
        if i == len(parts) - 1 and body == "" and eol == "":
            break
        out.append((body, eol))
        i += 2
    return out


def _iter_pascal_tokens(text: str):
    """Yield `(kind, slice_str)` where kind in {'code', 'ident', 'string', 'comment'}."""
    n = len(text)
    i = 0
    while i < n:
        ch = text[i]
        if ch == "'":
            j = i + 1
            while j < n:
                if text[j] == "'":
                    if j + 1 < n and text[j + 1] == "'":
                        j += 2
                        continue
                    j += 1
                    break
                if text[j] in "\r\n":
                    break
                j += 1
            yield ("string", text[i:j])
            i = j
            continue
        if ch == "{":
            j = text.find("}", i + 1)
            j = n if j < 0 else j + 1
            yield ("comment", text[i:j])
            i = j
            continue
        if ch == "(" and i + 1 < n and text[i + 1] == "*":
            j = text.find("*)", i + 2)
            j = n if j < 0 else j + 2
            yield ("comment", text[i:j])
            i = j
            continue
        if ch.isalpha() or ch == "_":
            j = i + 1
            while j < n and (text[j].isalnum() or text[j] == "_"):
                j += 1
            yield ("ident", text[i:j])
            i = j
            continue
        j = i + 1
        while j < n:
            c = text[j]
            if c in "'{(" or c.isalpha() or c == "_":
                break
            j += 1
        yield ("code", text[i:j])
        i = j


def _asm_line_mask(text: str) -> list[bool]:
    """Return a per-line boolean list marking lines that overlap a Pascal `asm ... end` block."""
    lines = _split_lines_preserving_eols(text)
    in_asm_line = [False] * len(lines)
    in_asm = False
    line_idx = 0
    for kind, tok in _iter_pascal_tokens(text):
        n_breaks = len(_LINE_SPLIT_RE.findall(tok))
        if kind == "ident":
            low = tok.lower()
            if low == "asm":
                in_asm = True
                if line_idx < len(in_asm_line):
                    in_asm_line[line_idx] = True
            elif low == "end" and in_asm:
                if line_idx < len(in_asm_line):
                    in_asm_line[line_idx] = True
                in_asm = False
            elif in_asm and line_idx < len(in_asm_line):
                in_asm_line[line_idx] = True
        elif in_asm:
            for k in range(line_idx, min(len(in_asm_line), line_idx + n_breaks + 1)):
                in_asm_line[k] = True
        line_idx += n_breaks
    return in_asm_line


def replace_pascal_identifiers(text: str, mapping_lower: dict[str, str]) -> tuple[str, int]:
    """Replace identifiers outside strings and comments, case-insensitively."""
    out: list[str] = []
    hits = 0
    for kind, tok in _iter_pascal_tokens(text):
        if kind == "ident":
            repl = mapping_lower.get(tok.lower())
            if repl is not None:
                out.append(repl)
                hits += 1
                continue
        out.append(tok)
    return "".join(out), hits


def wrap_long_pascal_lines(
    text: str,
    max_len: int = TP7_MAX_LINE_LEN,
    *,
    only_lines: set[int] | None = None,
) -> tuple[str, int, list[int]]:
    """Wrap Pascal lines exceeding `max_len`, preserving per-line EOLs & CP437 bytes.

    - If `only_lines` is given (0-based line indices), leaves untouched lines unmodified.
    - Never splits inside `asm ... end` blocks; returns 1-based line numbers of any
      over-long inline-asm lines in `unwrapped_asm_lines`.
    """
    pairs = _split_lines_preserving_eols(text)
    asm_mask = _asm_line_mask(text)
    wrapped_count = 0
    unwrapped_asm: list[int] = []
    out_chunks: list[str] = []

    for idx, (line, eol) in enumerate(pairs):
        should_check = (only_lines is None) or (idx in only_lines)
        if not should_check or len(line) <= max_len:
            out_chunks.append(line + eol)
            continue
        if idx < len(asm_mask) and asm_mask[idx]:
            unwrapped_asm.append(idx + 1)
            out_chunks.append(line + eol)
            continue

        wrap_eol = eol if eol else "\n"
        indent = re.match(r"^[ \t]*", line).group(0) + "  "
        cur = line
        while len(cur) > max_len:
            split_at = -1
            pos = 0
            for kind, tok in _iter_pascal_tokens(cur):
                if kind == "code":
                    for k, c in enumerate(tok):
                        cand = pos + k + 1
                        if cand <= max_len and c in ", ":
                            if cand > len(indent) + 4:
                                split_at = cand
                pos += len(tok)
                if pos > max_len:
                    break
            if split_at <= len(indent):
                break
            out_chunks.append(cur[:split_at].rstrip() + wrap_eol)
            cur = indent + cur[split_at:].lstrip()
            wrapped_count += 1
        out_chunks.append(cur + eol)

    return "".join(out_chunks), wrapped_count, unwrapped_asm


def _collect_source_identifiers(src_dir: str) -> set[str]:
    """Return lowercased set of all identifiers appearing in `src/*.{PAS,INC}`."""
    found: set[str] = set()
    if not os.path.isdir(src_dir):
        return found
    for fn in sorted(os.listdir(src_dir)):
        if not fn.upper().endswith((".PAS", ".INC")):
            continue
        p = os.path.join(src_dir, fn)
        if not os.path.isfile(p):
            continue
        with open(p, "rb") as f:
            txt = f.read().decode("latin-1")
        for kind, tok in _iter_pascal_tokens(txt):
            if kind == "ident":
                found.add(tok.lower())
    return found


def audit_project(s: tptc.Settings) -> AuditReport:
    """Scan symbols.toml, dseg.toml, and src/*.{PAS,INC} for generic placeholders."""
    gen_syms: list[tuple[str, str]] = []
    if s.symbols_file and os.path.exists(s.symbols_file):
        with open(s.symbols_file, "rb") as f:
            data = tomllib.load(f)
        for row in data.get("symbol", []):
            name = row.get("name", "")
            if GENERIC_FN_RE.search(name):
                gen_syms.append((row.get("unit", ""), name))

    gen_globs: list[tuple[int, str]] = []
    if s.dseg_file and os.path.exists(s.dseg_file):
        with open(s.dseg_file, "rb") as f:
            data = tomllib.load(f)
        for row in data.get("global", []):
            name = row.get("name", "")
            if GENERIC_GL_RE.match(name):
                gen_globs.append((int(row.get("offset", 0)), name))

    src_hits: list[tuple[str, int, str]] = []
    if os.path.isdir(s.src):
        for fn in sorted(os.listdir(s.src)):
            if not fn.upper().endswith((".PAS", ".INC")):
                continue
            p = os.path.join(s.src, fn)
            if not os.path.isfile(p):
                continue
            with open(p, "rb") as f:
                txt = f.read().decode("latin-1")
            lineno = 1
            for kind, tok in _iter_pascal_tokens(txt):
                if kind == "ident":
                    if SRC_GENERIC_FN_RE.fullmatch(tok) or SRC_GENERIC_GL_RE.fullmatch(tok):
                        src_hits.append((fn, lineno, tok))
                lineno += len(_LINE_SPLIT_RE.findall(tok))

    return AuditReport(gen_syms, gen_globs, src_hits)


def load_rename_map(path: str) -> list[RenameEntry]:
    """Read a TSV rename map: kind<TAB>unit<TAB>old<TAB>new[<TAB>source[<TAB>note]]."""
    entries: list[RenameEntry] = []
    with open(path, encoding="utf-8") as f:
        for idx, raw in enumerate(f, 1):
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            parts = line.split("\t")
            if idx == 1 and parts[0].lower() in ("kind", "type"):
                continue
            if len(parts) < 4:
                raise ValueError(f"{path}:{idx}: expected at least 4 tab-separated columns")
            entries.append(RenameEntry(
                kind=parts[0].strip().lower(),
                unit=parts[1].strip().upper(),
                old=parts[2].strip(),
                new=parts[3].strip(),
                source=parts[4].strip() if len(parts) > 4 else "",
                note=parts[5].strip() if len(parts) > 5 else "",
            ))
    return entries


def validate_renames(
    entries: list[RenameEntry],
    existing_symbols: set[str],
    existing_globals: set[str],
    unit_names: set[str],
    source_identifiers: set[str] | None = None,
) -> list[str]:
    """Validate rename entries for syntax, reserved words, ambiguity, and collisions."""
    errors: list[str] = []
    old_set = {e.old.lower() for e in entries}
    seen_old: dict[str, str] = {}
    seen_new: dict[str, str] = {}
    existing_all = existing_symbols | existing_globals | unit_names | (source_identifiers or set())
    existing_kept = existing_all - old_set

    for e in entries:
        if e.kind not in ("fn", "global"):
            errors.append(f"unknown kind {e.kind!r} for {e.old}")
        if not IDENT_RE.match(e.new):
            errors.append(f"invalid Pascal identifier {e.new!r} (from {e.old})")
            continue
        nl = e.new.lower()
        ol = e.old.lower()
        if nl in PASCAL_KEYWORDS:
            errors.append(f"reserved Pascal keyword {e.new!r} (from {e.old})")
        if ol in seen_old:
            errors.append(f"ambiguous/duplicate old identifier {e.old!r}")
        seen_old[ol] = nl
        if nl in seen_new and seen_new[nl] != ol:
            errors.append(f"duplicate target {e.new!r} (from both {seen_new[nl]} and {e.old})")
        seen_new[nl] = ol
        if nl in existing_kept and nl != ol:
            errors.append(f"collision: {e.old} -> {e.new} already exists in project")
    return errors


def _toml_replace_symbols(text: str, fn_entries: list[RenameEntry]) -> tuple[str, int]:
    """Update `re/symbols.toml` respecting each `fn` entry's optional `unit` filter."""
    by_unit: dict[str, dict[str, str]] = {}
    global_fn_map: dict[str, str] = {}
    for e in fn_entries:
        if e.unit:
            by_unit.setdefault(e.unit.upper(), {})[e.old.lower()] = e.new
        else:
            global_fn_map[e.old.lower()] = e.new
    all_fn_map = {e.old.lower(): e.new for e in fn_entries}

    blocks = re.split(r"(?m)(?=^\[\[symbol\]\])", text)
    hits = 0
    out_blocks: list[str] = []
    key_pat = re.compile(r'^(\s*(?:name|nested_in|signature)\s*=\s*")([^"]*)(")', re.M)

    for blk in blocks:
        if not blk.lstrip().startswith("[[symbol]]"):
            out_blocks.append(blk)
            continue
        m_u = re.search(r'^\s*unit\s*=\s*"([^"]+)"', blk, re.M)
        blk_unit = m_u.group(1).upper() if m_u else ""
        # Match unit-scoped entries for this unit plus unscoped fn entries
        scope_map = dict(global_fn_map)
        if blk_unit in by_unit:
            scope_map.update(by_unit[blk_unit])

        def _sub(m: re.Match) -> str:
            nonlocal hits
            prefix, val, suffix = m.groups()
            if prefix.lstrip().startswith("signature"):
                new_val, n = replace_pascal_identifiers(val, all_fn_map)
                if n:
                    hits += n
                    return prefix + new_val + suffix
                return m.group(0)
            repl = scope_map.get(val.lower())
            if repl is not None:
                hits += 1
                return prefix + repl + suffix
            return m.group(0)

        out_blocks.append(key_pat.sub(_sub, blk))

    return "".join(out_blocks), hits


def _toml_replace_dseg(text: str, global_map: dict[str, str]) -> tuple[str, int]:
    """Update `name = "..."` fields in `re/dseg.toml` for `kind == "global"` entries only."""
    hits = 0
    key_pat = re.compile(r'^(\s*name\s*=\s*")([^"]*)(")', re.M)

    def _sub(m: re.Match) -> str:
        nonlocal hits
        repl = global_map.get(m.group(2).lower())
        if repl is not None:
            hits += 1
            return m.group(1) + repl + m.group(3)
        return m.group(0)

    return key_pat.sub(_sub, text), hits


def _stage_and_commit_writes(writes: list[tuple[str, bytes]]) -> None:
    """Write every target to a sibling temp file, then `os.replace` all of them."""
    staged: list[tuple[str, str]] = []
    try:
        for dest, payload in writes:
            d = os.path.dirname(os.path.abspath(dest))
            os.makedirs(d, exist_ok=True)
            fd, tmp_path = tempfile.mkstemp(prefix=".tprename-", dir=d)
            try:
                with os.fdopen(fd, "wb") as f:
                    f.write(payload)
            except Exception:
                os.unlink(tmp_path)
                raise
            staged.append((tmp_path, dest))
        for tmp_path, dest in staged:
            os.replace(tmp_path, dest)
    except Exception:
        for tmp_path, _ in staged:
            if os.path.exists(tmp_path):
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass
        raise


def apply_renames(
    s: tptc.Settings,
    entries: list[RenameEntry],
    *,
    dry_run: bool = False,
    write_docs: bool = False,
) -> dict[str, object]:
    """Validate and apply a rename map across sources and TOML registries."""
    syms = tpmap.load_symbols(s.symbols_file) if (s.symbols_file and os.path.exists(s.symbols_file)) else []
    dsegs = tpmap.load_dseg(s.dseg_file) if (s.dseg_file and os.path.exists(s.dseg_file)) else []
    units = tpmap.load_units(s.units_file) if (s.units_file and os.path.exists(s.units_file)) else []
    src_idents = _collect_source_identifiers(s.src)

    errs = validate_renames(
        entries,
        {x.name.lower() for x in syms},
        {x.name.lower() for x in dsegs},
        {u.id.lower() for u in units},
        source_identifiers=src_idents,
    )
    if errs:
        raise ValueError("Rename validation failed:\n  " + "\n  ".join(errs[:25]))

    fn_entries = [e for e in entries if e.kind == "fn"]
    gl_entries = [e for e in entries if e.kind == "global"]
    mapping_lower = {e.old.lower(): e.new for e in entries}
    global_map_lower = {e.old.lower(): e.new for e in gl_entries}

    stats: dict[str, object] = {
        "src_files": 0,
        "src_hits": 0,
        "wrapped_lines": 0,
        "unwrapped_asm_lines": [],
        "sym_hits": 0,
        "dseg_hits": 0,
        "dseg_promoted": 0,
    }
    pending_writes: list[tuple[str, bytes]] = []

    # 1. Source files (.PAS / .INC)
    if os.path.isdir(s.src):
        for fn in sorted(os.listdir(s.src)):
            if not fn.upper().endswith((".PAS", ".INC")):
                continue
            p = os.path.join(s.src, fn)
            if not os.path.isfile(p):
                continue
            with open(p, "rb") as f:
                raw_txt = f.read().decode("latin-1")
            new_txt, hits = replace_pascal_identifiers(raw_txt, mapping_lower)
            if hits:
                old_lines = _split_lines_preserving_eols(raw_txt)
                new_lines = _split_lines_preserving_eols(new_txt)
                changed_idx = {
                    i for i in range(len(new_lines))
                    if i >= len(old_lines) or new_lines[i][0] != old_lines[i][0]
                }
                new_txt, wrapped, unwrapped_asm = wrap_long_pascal_lines(new_txt, only_lines=changed_idx)
                stats["src_files"] = int(stats["src_files"]) + 1
                stats["src_hits"] = int(stats["src_hits"]) + hits
                stats["wrapped_lines"] = int(stats["wrapped_lines"]) + wrapped
                for ln in unwrapped_asm:
                    stats["unwrapped_asm_lines"].append(f"{fn}:{ln}")
                pending_writes.append((p, new_txt.encode("latin-1")))

    # 2. re/symbols.toml (fn entries only, honoring unit scope)
    if s.symbols_file and os.path.exists(s.symbols_file) and fn_entries:
        with open(s.symbols_file, encoding="utf-8") as f:
            stxt = f.read()
        new_stxt, shits = _toml_replace_symbols(stxt, fn_entries)
        stats["sym_hits"] = shits
        if shits:
            pending_writes.append((s.symbols_file, new_stxt.encode("utf-8")))

    # 3. re/dseg.toml (global entries only + auto-promote implicit dsXXXX)
    if s.dseg_file and os.path.exists(s.dseg_file) and gl_entries:
        with open(s.dseg_file, encoding="utf-8") as f:
            dtxt = f.read()
        existing_dseg_names = {g.name.lower() for g in dsegs}
        new_dtxt, dhits = _toml_replace_dseg(dtxt, global_map_lower)
        stats["dseg_hits"] = dhits
        appended: list[str] = []
        for e in gl_entries:
            if e.old.lower() not in existing_dseg_names:
                m_ds = IMPLICIT_DS_RE.match(e.old)
                if m_ds:
                    off = int(m_ds.group(1), 16)
                    appended.append(
                        f"\n[[global]]\n"
                        f"offset = 0x{off:04X}\n"
                        f'name = "{e.new}"\n'
                        f"size = 0\n"
                        f"# promoted from implicit {e.old}\n"
                    )
                    stats["dseg_promoted"] = int(stats["dseg_promoted"]) + 1
        if appended:
            new_dtxt = new_dtxt.rstrip() + "\n" + "".join(appended)
        if dhits or appended:
            pending_writes.append((s.dseg_file, new_dtxt.encode("utf-8")))

    # 4. Optional docs/RENAME_PROVENANCE.md + docs/RENAME_MAP.tsv
    if write_docs:
        docs_dir = os.path.join(s.root, "docs")
        map_lines = ["kind\tunit\told\tnew\tsource\tnote\n"]
        for e in entries:
            map_lines.append(f"{e.kind}\t{e.unit}\t{e.old}\t{e.new}\t{e.source}\t{e.note}\n")
        pending_writes.append((os.path.join(docs_dir, "RENAME_MAP.tsv"), "".join(map_lines).encode("utf-8")))

        by_src: dict[str, int] = {}
        for e in entries:
            by_src[e.source or "unspecified"] = by_src.get(e.source or "unspecified", 0) + 1
        prov_lines = [
            "# Symbol and Global Naming Provenance\n\n",
            f"Applied {len(entries)} renames ({stats['src_hits']} source token updates across "
            f"{stats['src_files']} files; {stats['wrapped_lines']} lines wrapped for TP7 127-char limit).\n\n",
            "| Source | Count |\n|---|---:|\n",
        ]
        for src, cnt in sorted(by_src.items(), key=lambda kv: (-kv[1], kv[0])):
            prov_lines.append(f"| {src} | {cnt} |\n")
        pending_writes.append((os.path.join(docs_dir, "RENAME_PROVENANCE.md"), "".join(prov_lines).encode("utf-8")))

    if not dry_run and pending_writes:
        _stage_and_commit_writes(pending_writes)

    return stats


def main(argv: list[str] | None = None) -> int:
    sys.path.insert(0, os.path.join(EXHUME, "tools"))
    import config

    cfg_path, rest = config.pop_config(argv if argv is not None else sys.argv[1:])
    ap = argparse.ArgumentParser(prog="tprename.py", description="Audit or apply safe Pascal symbol/global renames.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("audit", help="check for remaining generic placeholder names")
    p_app = sub.add_parser("apply", help="apply a TSV rename map safely")
    p_app.add_argument("map_tsv", help="path to TSV rename map")
    p_app.add_argument("--dry-run", action="store_true", help="validate and report counts without modifying files")
    p_app.add_argument("--write-docs", action="store_true", help="write docs/RENAME_PROVENANCE.md and docs/RENAME_MAP.tsv")
    args = ap.parse_args(rest)

    cfg = config.load(cfg_path)
    s = tptc.Settings.from_config(cfg)

    if args.cmd == "audit":
        rep = audit_project(s)
        print(f"generic_symbols={len(rep.generic_symbols)} generic_globals={len(rep.generic_globals)} "
              f"source_hits={len(rep.source_hits)}")
        for u, n in rep.generic_symbols[:15]:
            print(f"  SYM  {u}.{n}")
        for o, n in rep.generic_globals[:15]:
            print(f"  GLOB 0x{o:04X} {n}")
        for fn, ln, tok in rep.source_hits[:15]:
            print(f"  SRC  {fn}:{ln} {tok}")
        return 0 if rep.clean else 1

    entries = load_rename_map(args.map_tsv)
    stats = apply_renames(s, entries, dry_run=args.dry_run, write_docs=args.write_docs)
    mode = "DRY-RUN" if args.dry_run else "APPLIED"
    print(f"{mode}: {len(entries)} entries -> {stats['src_hits']} src hits in {stats['src_files']} files, "
          f"{stats['wrapped_lines']} lines wrapped, {stats['sym_hits']} symbol updates, "
          f"{stats['dseg_hits']} dseg updates, {stats['dseg_promoted']} dsXXXX promoted")
    for loc in stats["unwrapped_asm_lines"]:
        print(f"  WARNING: over-127-char inline asm line left unwrapped: {loc}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
