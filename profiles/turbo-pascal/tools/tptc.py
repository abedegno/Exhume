"""Turbo Pascal toolchain runner, settings loader, directive parser, and RTL version pinner.

Wraps Exhume's headless DOS runner (`tools/dosrun.mjs`, supporting emu2, DOSBox-X,
DOSBox Staging, and js-dos) to invoke user-supplied TPC.EXE / BPC.EXE and TASM.EXE.
No Borland binaries are bundled or committed.

Usage:
    python3 profiles/turbo-pascal/tools/tptc.py compile SRC.PAS [--config PATH] [--opts "..."]
    python3 profiles/turbo-pascal/tools/tptc.py probe --candidates DIR1 [DIR2 ...] [--config PATH]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import asdict, dataclass, field
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
EXHUME = os.path.normpath(os.path.join(HERE, "..", "..", ".."))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import tpimage
import tpmap
import tpx86
import tplock
import tpprobe


class ToolError(RuntimeError):
    """Raised when configuration, toolchain invocation, or compilation fails."""


@dataclass
class ExternalObjSpec:
    unit: str
    obj: str
    asm: str = ""
    opts: str = "/ml"


@dataclass
class Settings:
    name: str
    root: str
    src: str
    build: str
    matched: str
    exe_path: str | None
    packed_exe: str | None
    ovr_path: str | None
    dgroup_para: int | None
    toolchain_home: str | None
    compiler: str
    default_opts: str
    detailed_opts: str
    tasm_command: str
    tasm_opts: str
    program: str
    globals_unit: str
    units_file: str
    symbols_file: str
    dseg_file: str
    rtl_units: tuple[str, ...]
    data_pad: int
    code_pad_procs: int
    external_objs: list[ExternalObjSpec] = field(default_factory=list)
    exact_rebuild: bool = False
    known_diffs: dict[int, tuple[int, int]] = field(default_factory=dict)
    timeout: int = 300
    config_path: str = ""
    config_sha256: str = ""
    profile_sha256: str = ""
    toolchain_lock: str = ""
    log_success_re: str = r"\d+ lines, (?:[\d.]+ seconds, )?\d+ bytes code"
    log_fatal_re: str = r"(Error \d+:|Fatal:)"

    @classmethod
    def from_config(cls, cfg) -> "Settings":
        raw = cfg.raw
        b = raw.get("binary", {})
        t = raw.get("toolchain", {})
        p = raw.get("pascal", {})
        pg = p.get("gate", {})
        prof_p = cfg.profile.get("pascal", {})
        prof_a = cfg.profile.get("asm", {})
        prof_l = cfg.profile.get("log", {})

        def _rel(val: str | None, default: str | None = None) -> str | None:
            v = val if val is not None else default
            if not v:
                return None
            return os.path.normpath(os.path.join(cfg.root, v))

        exe_path = cfg.exe_path or cfg.image
        ovr_path = _rel(b.get("ovr"))
        packed_exe = _rel(b.get("packed_exe"))

        ext_objs: list[ExternalObjSpec] = []
        for item in p.get("external_objs", []):
            ext_objs.append(
                ExternalObjSpec(
                    unit=item["unit"].upper(),
                    obj=_rel(item["obj"]) or "",
                    asm=_rel(item.get("asm")) or "",
                    opts=item.get("opts", prof_a.get("default_opts", "/ml")),
                )
            )

        known = {int(o): (int(a), int(bv)) for o, a, bv in pg.get("known_diffs", [])}
        rtl = tuple(u.upper() for u in p.get("rtl_units", prof_p.get("rtl_units", ["SYSTEM", "CRT", "DOS", "OVERLAY"])))

        return cls(
            name=cfg.name,
            root=cfg.root,
            src=cfg.src,
            build=cfg.build,
            matched=cfg.matched,
            exe_path=exe_path,
            packed_exe=packed_exe,
            ovr_path=ovr_path,
            dgroup_para=int(b["dgroup_para"]) if "dgroup_para" in b else None,
            toolchain_home=cfg.home,
            compiler=t.get("compiler", prof_p.get("compiler", "TPC.EXE")),
            default_opts=t.get("opts", prof_p.get("default_opts", "/B /GS /GP")),
            detailed_opts=prof_p.get("detailed_opts", "/B /GD"),
            tasm_command=prof_a.get("command", "TASM {opts} {file}"),
            tasm_opts=t.get("asm_opts", prof_a.get("default_opts", "/ml")),
            program=p.get("program", "MAIN").upper(),
            globals_unit=p.get("globals_unit", "").upper(),
            units_file=_rel(p.get("units_file"), "re/units.toml") or "",
            symbols_file=_rel(p.get("symbols_file"), "re/symbols.toml") or "",
            dseg_file=_rel(p.get("dseg_file"), "re/dseg.toml") or "",
            rtl_units=rtl,
            data_pad=int(p.get("data_pad", 64)),
            code_pad_procs=int(p.get("code_pad_procs", 1)),
            external_objs=ext_objs,
            exact_rebuild=bool(pg.get("exact_rebuild", False)),
            known_diffs=known,
            timeout=int(t.get("timeout", 300)),
            toolchain_lock=_rel(p.get("toolchain_lock")) or "",
            config_path=cfg.file,
            config_sha256=cfg.config_sha256,
            profile_sha256=cfg.profile_sha256,
            log_success_re=prof_l.get("success", r"\d+ lines, (?:[\d.]+ seconds, )?\d+ bytes code"),
            log_fatal_re=prof_l.get("fatal", r"(Error \d+:|Fatal:)"),
        )


# ---------------------------------------------------------------- Pascal source directives

_INCLUDE_RE = re.compile(r"\{\$I\s+([^}\s]+)\s*\}", re.I)
_OPTS_RE = re.compile(r"\{\s*opts:\s*([^}]+?)\s*\}", re.I)
_STUB_RE = re.compile(
    r"^\s*\{@stub\}\s*(?:procedure|function)\s+([A-Za-z_][A-Za-z0-9_]*)\b",
    re.I | re.M,
)
_STUB_INIT_RE = re.compile(r"\{@stub-init\}", re.I)
_ABSOLUTE_RE = re.compile(
    r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*:\s*[^;]+?\babsolute\s+([A-Za-z_][A-Za-z0-9_]*)\s*;",
    re.I | re.M,
)


def parse_pascal_directives(text: str) -> dict:
    """Extract Turbo Pascal source directives (`{ opts: ... }`, `{@stub}`, `{$I ...}`, `absolute`)."""
    opts_m = _OPTS_RE.search(text[:4000])
    stubs = [m.group(1) for m in _STUB_RE.finditer(text)]
    includes = [m.group(1) for m in _INCLUDE_RE.finditer(text)]
    aliases = {m.group(1).upper(): m.group(2).upper() for m in _ABSOLUTE_RE.finditer(text)}
    return {
        "opts": opts_m.group(1).strip() if opts_m else None,
        "stubs": stubs,
        "has_stub_init": bool(_STUB_INIT_RE.search(text)),
        "includes": includes,
        "absolute_aliases": aliases,
    }


def unit_source_hash(src_path: str, search_dirs: list[str] | None = None) -> str:
    """Hash a Pascal source file together with any `{$I ...}` include files it pulls in."""
    h = hashlib.sha256()
    seen: set[str] = set()
    dirs = [os.path.dirname(os.path.abspath(src_path))] + list(search_dirs or [])

    def _visit(path: str) -> None:
        real = os.path.realpath(path)
        if real in seen or not os.path.exists(real):
            return
        seen.add(real)
        with open(real, "rb") as f:
            raw = f.read()
        h.update(os.path.basename(real).upper().encode("ascii"))
        h.update(b"\x00")
        h.update(raw)
        h.update(b"\x00")
        text = raw.decode("latin-1")
        for inc in _INCLUDE_RE.findall(text):
            cand_names = [inc, inc + ".INC", inc + ".PAS"]
            for d in dirs:
                if not os.path.isdir(d):
                    continue
                entries = {e.upper(): e for e in os.listdir(d)}
                for cn in cand_names:
                    hit = entries.get(cn.upper())
                    if hit:
                        _visit(os.path.join(d, hit))
                        break

    _visit(src_path)
    return h.hexdigest()


# ---------------------------------------------------------------- Toolchain execution

@dataclass
class CompileResult:
    ok: bool
    exe_path: str | None
    map_path: str | None
    ovr_path: str | None
    log: str


def compiled_ok(log: str, success_re: str = r"\d+ lines, (?:[\d.]+ seconds, )?\d+ bytes code",
                fatal_re: str = r"(Error \d+:|Fatal:)") -> bool:
    """Return True when TPC's build log reports a clean compile summary with no errors."""
    return bool(re.search(success_re, log)) and not bool(re.search(fatal_re, log))


def _ci_find(directory: str, name: str) -> str | None:
    if not os.path.isdir(directory):
        return None
    target = name.upper()
    for entry in os.listdir(directory):
        if entry.upper() == target:
            return os.path.join(directory, entry)
    return None


class Toolchain:
    """Runs Turbo Pascal (TPC.EXE / BPC.EXE) and TASM through Exhume's tools/dosrun.mjs."""

    def __init__(self, settings: Settings, runner=None):
        self.s = settings
        # Optional injectable runner callable(work_dir, main_pas, files, opts, need_ovr) -> CompileResult
        # for deterministic synthetic tests without proprietary DOS binaries.
        self._runner = runner

    def _check_home(self, home: str | None = None) -> str:
        tc_home = home or self.s.toolchain_home
        if not tc_home or not os.path.isdir(tc_home):
            raise ToolError(
                f"Turbo Pascal toolchain directory not found: {tc_home!r} "
                f"(set [toolchain] home in exhume.toml)"
            )
        if _ci_find(tc_home, self.s.compiler) is None:
            raise ToolError(f"{self.s.compiler} not found in {tc_home}")
        # Explicit homes are used by probe to inspect alternatives; ordinary
        # builds must match the configured lock before invoking any compiler.
        if home is None:
            self.verify_lock(tc_home)
        return tc_home

    def verify_lock(self, home=None):
        """Validate configured inputs even when a gate would otherwise use cached results."""
        if self.s.toolchain_lock:
            try:
                with open(self.s.toolchain_lock, encoding="utf-8") as stream:
                    tplock.verify(home or self.s.toolchain_home, json.load(stream))
            except (OSError, ValueError, TypeError) as error:
                raise ToolError(f"Toolchain lock failed: {error}") from error

    def compile(
        self,
        out_dir: str,
        main_pas: str,
        *,
        extra_files: dict[str, str] | None = None,
        opts: str | None = None,
        need_ovr: bool = False,
        collect_ovr: bool = False,
        toolchain_home: str | None = None,
    ) -> CompileResult:
        """Compile main_pas (plus extra_files {DOS_NAME: host_path}) into out_dir."""
        os.makedirs(out_dir, exist_ok=True)
        main_dos = os.path.basename(main_pas).upper()
        stem = os.path.splitext(main_dos)[0]
        if len(stem) > 8 or not main_dos.endswith(".PAS"):
            raise ToolError(f"DOS 8.3 .PAS filename required for TPC, got {main_dos!r}")

        files_map: dict[str, str] = {main_dos: main_pas}
        if extra_files:
            for k, v in extra_files.items():
                files_map[k.upper()] = v

        use_opts = opts if opts is not None else self.s.default_opts
        if self._runner is not None:
            return self._runner(out_dir, main_dos, files_map, use_opts, need_ovr)

        tc_home = self._check_home(toolchain_home)
        # Remove stale outputs before running so a failed compile never reuses old bytes.
        for ext in (".EXE", ".MAP", ".OVR", ".TPU", ".LOG"):
            old = _ci_find(out_dir, stem + ext)
            if old and os.path.exists(old):
                os.unlink(old)

        dosrun = os.path.join(EXHUME, "tools", "dosrun.mjs")

        def _invoke(batch_lines: list[str]) -> tuple[subprocess.CompletedProcess, str]:
            cmd = [
                "node", dosrun, out_dir,
                "--stage", tc_home,
                "-t", str(self.s.timeout),
            ]
            for dos_name, host_path in sorted(files_map.items()):
                cmd += ["-f", f"{host_path}={dos_name}"]
            for line in batch_lines:
                cmd += ["-c", line]
            cmd += ["-O", f"{stem}.EXE", "-O", f"{stem}.MAP"]
            if need_ovr or collect_ovr:
                cmd += ["-O", f"{stem}.OVR"]
            p = subprocess.run(cmd, capture_output=True, text=True)
            lp = _ci_find(out_dir, "RUN.LOG")
            if lp and os.path.exists(lp):
                with open(lp, "rb") as f:
                    lt = f.read().decode("latin-1").replace("\r", "\n")
            else:
                lt = (p.stdout + "\n" + p.stderr).strip()
            return p, lt

        proc, log_text = _invoke([f"{self.s.compiler} {use_opts} {main_dos}"])
        if "Error 1: Out of memory" in log_text and not re.search(r"[/\-]L\b", use_opts, re.IGNORECASE):
            # Large multi-unit DOS builds can exhaust real-mode TPC's 640KB heap when
            # the link buffer sits in RAM; retry with /L (link buffer on disk).
            disk_opts = f"{use_opts} /L".strip()
            proc, log_text = _invoke([f"{self.s.compiler} {disk_opts} {main_dos}"])

        exe_p = _ci_find(out_dir, f"{stem}.EXE")
        map_p = _ci_find(out_dir, f"{stem}.MAP")
        ovr_p = _ci_find(out_dir, f"{stem}.OVR")
        ok = (
            proc.returncode == 0
            and exe_p is not None
            and map_p is not None
            and (not need_ovr or ovr_p is not None)
            and compiled_ok(log_text, self.s.log_success_re, self.s.log_fatal_re)
        )
        return CompileResult(ok=ok, exe_path=exe_p, map_path=map_p, ovr_path=ovr_p, log=log_text)

    def assemble(self, out_dir: str, asm_path: str, opts: str | None = None,
                 toolchain_home: str | None = None) -> tuple[bool, str | None, str]:
        """Assemble an external .ASM file to .OBJ with TASM for `{$L ...}` linkage."""
        os.makedirs(out_dir, exist_ok=True)
        asm_dos = os.path.basename(asm_path).upper()
        stem = os.path.splitext(asm_dos)[0]
        tc_home = self._check_home(toolchain_home)
        use_opts = opts if opts is not None else self.s.tasm_opts
        dosrun = os.path.join(EXHUME, "tools", "dosrun.mjs")
        cmd = [
            "node", dosrun, out_dir,
            "--stage", tc_home,
            "-t", str(self.s.timeout),
            "-f", f"{asm_path}={asm_dos}",
            "-c", self.s.tasm_command.format(opts=use_opts, file=asm_dos),
            "-O", f"{stem}.OBJ",
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True)
        log_path = _ci_find(out_dir, "RUN.LOG")
        if log_path:
            with open(log_path, "rb") as f:
                log_text = f.read().decode("latin-1")
        else:
            log_text = proc.stdout + proc.stderr
        obj_p = _ci_find(out_dir, f"{stem}.OBJ")
        ok = proc.returncode == 0 and obj_p is not None and "Error" not in log_text
        return ok, obj_p, log_text


# ---------------------------------------------------------------- RTL version pinning

RTL_PROBE_SOURCE = """\
program RTLPROBE;
uses {uses};
var
  f: file;
  t: text;
  s: string;
  p: pointer;
  x: real;
begin
  s := 'probe';
  x := 1.5;
  GetMem(p, 16);
  FreeMem(p, 16);
  Assign(f, 'NUL');
  Assign(t, 'NUL');
  WriteLn(s, x:4:1);
end.
"""


@dataclass
class RTLCompareResult:
    unit: str
    target_bytes: int
    probe_bytes: int
    equal: int
    reloc: int
    near_branch: int
    far_target: int
    data_ref: int
    padding: int
    unexplained: int

    @property
    def matched(self) -> bool:
        return self.target_bytes > 0 and self.unexplained == 0


def compare_rtl_unit(
    target_code: bytes,
    target_relocs: set[int],
    probe_code: bytes,
    probe_relocs: set[int],
    *,
    unit: str = "SYSTEM",
) -> RTLCompareResult:
    """Compare a target RTL unit code segment against a candidate compiler's compiled RTL unit.

    Classifies every differing byte at aligned instruction offsets into:
      equal, reloc (MZ segment fixup), near_branch (E8/E9 rel16), far_target (9A/EA off16),
      data_ref (direct DS [disp16] operand), padding (trailing 00 bytes), or unexplained.
    """
    t_insns = tpx86.decode_all(target_code)
    p_insns = tpx86.decode_all(probe_code)
    t_len = len(target_code)
    p_len = len(probe_code)

    # Trim trailing zero paragraph padding for comparison
    t_trim = t_len
    while t_trim > 0 and target_code[t_trim - 1] == 0:
        t_trim -= 1
    p_trim = p_len
    while p_trim > 0 and probe_code[p_trim - 1] == 0:
        p_trim -= 1

    equal = reloc = near_branch = far_target = data_ref = unexplained = 0
    padding = (t_len - t_trim)

    # Pass 1: collect observed DGROUP data-layout deltas from direct DS [disp16] operands
    # AND repeated `mov reg16, imm16` (B8..BF) shifts (System's Input/Output BSS block shifts
    # as a group by a second constant delta distinct from initialized System DATA).
    p_by_off = {ins.offset: ins for ins in p_insns}
    data_deltas: set[int] = set()
    imm_delta_counts: dict[int, int] = {}
    for tins in t_insns:
        if tins.offset >= t_trim:
            break
        pins = p_by_off.get(tins.offset)
        if pins is None or pins.length != tins.length or pins.opcode != tins.opcode:
            continue
        if tins.disp_span and tins.is_direct_mem and not tins.uses_bp and tins.disp_span[1] == 2:
            tv = tins.read_span_u16(tins.disp_span)
            pv = pins.read_span_u16(pins.disp_span)
            if tv != pv:
                data_deltas.add((tv - pv) & 0xFFFF)
        elif 0xB8 <= tins.opcode <= 0xBF and tins.imm_span and tins.imm_span[1] == 2 and pins.imm_span:
            off_imm = tins.offset + tins.imm_span[0]
            if off_imm not in target_relocs and off_imm not in probe_relocs:
                tv = tins.read_span_u16(tins.imm_span)
                pv = pins.read_span_u16(pins.imm_span)
                if tv != pv:
                    d = (tv - pv) & 0xFFFF
                    imm_delta_counts[d] = imm_delta_counts.get(d, 0) + 1
    for d, cnt in imm_delta_counts.items():
        if cnt >= 2:
            data_deltas.add(d)

    # Walk instructions while aligned by offset
    for tins in t_insns:
        if tins.offset >= t_trim:
            break
        pins = p_by_off.get(tins.offset)
        if pins is None or pins.length != tins.length or pins.opcode != tins.opcode:
            unexplained += tins.length
            continue
        imm_is_dgroup = False
        if tins.imm_span and tins.imm_span[1] == 2 and pins.imm_span:
            tv = tins.read_span_u16(tins.imm_span)
            pv = pins.read_span_u16(pins.imm_span)
            if tv != pv and ((tv - pv) & 0xFFFF) in data_deltas:
                imm_is_dgroup = True
        for i in range(tins.length):
            off = tins.offset + i
            if tins.raw[i] == pins.raw[i]:
                equal += 1
                continue
            # Check MZ segment relocation (2-byte word)
            if (off in target_relocs or (off - 1) in target_relocs) and (
                off in probe_relocs or (off - 1) in probe_relocs
            ):
                reloc += 1
            elif tins.branch_span and tins.branch_span[0] <= i < tins.branch_span[0] + tins.branch_span[1]:
                near_branch += 1
            elif tins.far_span and (
                tins.far_span[0] <= i < tins.far_span[0] + 2
                or tins.far_span[1] <= i < tins.far_span[1] + 2
            ):
                if tins.far_span[1] <= i < tins.far_span[1] + 2:
                    reloc += 1
                else:
                    far_target += 1
            elif tins.disp_span and tins.is_direct_mem and not tins.uses_bp and (
                tins.disp_span[0] <= i < tins.disp_span[0] + tins.disp_span[1]
            ):
                data_ref += 1
            elif imm_is_dgroup and tins.imm_span and (
                tins.imm_span[0] <= i < tins.imm_span[0] + tins.imm_span[1]
            ):
                data_ref += 1
            else:
                unexplained += 1

    return RTLCompareResult(
        unit=unit,
        target_bytes=t_len,
        probe_bytes=p_len,
        equal=equal,
        reloc=reloc,
        near_branch=near_branch,
        far_target=far_target,
        data_ref=data_ref,
        padding=padding,
        unexplained=unexplained,
    )


def probe_candidates(tc, settings, candidates, unit_names, source=None):
    """Compile each candidate once; compare all requested units without guessing."""
    if not settings.exe_path or not os.path.isfile(settings.exe_path):
        raise ToolError(f"Target executable not found: {settings.exe_path}")
    names = list(dict.fromkeys(name.upper() for name in unit_names))
    registered = {unit.id: unit for unit in tpmap.load_units(settings.units_file)}
    for name in names:
        if name not in registered:
            raise ToolError(f"Unit {name} not found in {settings.units_file}")
    target = tpimage.MZImage.parse(Path(settings.exe_path).read_bytes())
    uses = ", ".join(unit for unit in settings.rtl_units if unit != "SYSTEM")
    default_source = RTL_PROBE_SOURCE.format(uses=uses if uses else "Dos")
    if not uses:
        default_source = default_source.replace("uses Dos;\n", "")
    rows, compiled = [], {}
    for candidate in dict.fromkeys(os.path.abspath(c) for c in candidates):
        row = {"candidate": candidate, "units": {}, "files": {}, "errors": []}
        rows.append(row)
        try:
            files = tplock.files_by_name(candidate)
            support = {settings.compiler.upper(), "TURBO.TPL", "GRAPH.TPU", "EGAVGA.BGI"}
            support.update(name + ".TPU" for name in settings.rtl_units)
            row["files"] = tplock.capture(candidate, sorted(support & set(files)))["files"]
            with tempfile.TemporaryDirectory(prefix="exhume-tp-probe-") as temporary:
                pas = Path(temporary) / "RTLPROBE.PAS"
                pas.write_bytes(Path(source).read_bytes() if source else default_source.encode("ascii"))
                extra = {}
                if source:
                    for entry in Path(source).resolve().parent.iterdir():
                        if entry.is_file() and entry.suffix.upper() in (".PAS", ".INC", ".OBJ", ".TPU") and len(entry.stem) <= 8:
                            extra[entry.name.upper()] = str(entry)
                    extra.pop("RTLPROBE.PAS", None)
                result = tc.compile(temporary, str(pas), extra_files=extra, toolchain_home=candidate)
                if not result.ok or not result.exe_path or not result.map_path:
                    row["compile_log"] = result.log
                    raise ToolError("COMPILE FAILED; see compile_log in JSON and use a supported probe source")
                image = tpimage.MZImage.parse(Path(result.exe_path).read_bytes())
                mapping = tpmap.MapFile.parse(Path(result.map_path).read_text(encoding="latin-1"))
                compiled[candidate] = {}
                for name in names:
                    unit = registered[name]
                    start = unit.segment * 16
                    target_code = target.image[start:start + unit.size]
                    segment = mapping.segment_by_name(name, "CODE")
                    if segment is None:
                        row["units"][name] = {"matched": False, "unexplained": unit.size}
                        row["errors"].append(f"{name}: not retained by probe; supply --source exercising it")
                        continue
                    code = image.image[segment.start:segment.start + segment.length]
                    comparison = compare_rtl_unit(
                        target_code, {off - start for off in target.relocs if start <= off < start + unit.size},
                        code, {off - segment.start for off in image.relocs if segment.start <= off < segment.start + segment.length},
                        unit=name)
                    row["units"][name] = dict(asdict(comparison), matched=comparison.matched)
                    compiled[candidate][name] = code
        except (OSError, ValueError, ToolError) as error:
            row["errors"].append(str(error))
    for name in names:
        unit = registered[name]
        codes = {candidate: units[name] for candidate, units in compiled.items() if name in units}
        counts = tpprobe.exclusive_windows(target.image[unit.segment * 16:unit.segment * 16 + unit.size], codes)
        for row in rows:
            if name in row["units"]:
                row["units"][name]["exclusive_exact_windows"] = counts.get(row["candidate"], 0)
    report = tpprobe.rank_candidates(rows)
    report["requested_units"] = names
    report["target_sha256"] = hashlib.sha256(Path(settings.exe_path).read_bytes()).hexdigest()
    return report


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_c = sub.add_parser("compile", help="compile one Pascal program with TPC and print log")
    p_c.add_argument("src")
    p_c.add_argument("--config", help="path to exhume.toml")
    p_c.add_argument("--opts", help="override TPC options")
    p_c.add_argument("--out", help="output directory")

    p_pr = sub.add_parser("probe", help="compare candidate TPC/TURBO.TPL installations against target RTL")
    p_pr.add_argument("--candidates", nargs="+", required=True, help="toolchain directories to test")
    p_pr.add_argument("--config", help="path to exhume.toml")
    unit_flags = p_pr.add_mutually_exclusive_group()
    unit_flags.add_argument("--unit", help="single RTL unit (default SYSTEM; legacy option)")
    unit_flags.add_argument("--units", nargs="+", help="compare multiple RTL units together")
    p_pr.add_argument("--source", help="custom probe Pascal source exercising target library operations")
    p_pr.add_argument("--json", dest="json_path", help="write structured evidence and ambiguity report")

    args = ap.parse_args(argv)
    sys.path.insert(0, os.path.join(EXHUME, "tools"))
    import config

    cfg = config.load(config.find(args.config))
    s = Settings.from_config(cfg)
    tc = Toolchain(s)

    if args.cmd == "compile":
        src = os.path.abspath(args.src)
        stem = os.path.splitext(os.path.basename(src))[0].upper()
        out_dir = args.out or os.path.join(s.build, "tpc", stem)
        extra: dict[str, str] = {}
        for entry in os.listdir(os.path.dirname(src)):
            if entry.upper().endswith((".PAS", ".INC", ".OBJ")) and len(os.path.splitext(entry)[0]) <= 8:
                extra[entry.upper()] = os.path.join(os.path.dirname(src), entry)
        res = tc.compile(out_dir, src, extra_files=extra, opts=args.opts)
        print(res.log)
        if not res.ok:
            return 1
        print(f"tptc: compiled -> {res.exe_path}, {res.map_path}")
        return 0

    if args.cmd == "probe":
        try:
            report = probe_candidates(tc, s, args.candidates,
                                      args.units or [args.unit or "SYSTEM"], args.source)
        except (OSError, ValueError, ToolError) as error:
            ap.error(str(error))
        if args.json_path:
            destination = Path(args.json_path)
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_text(json.dumps(report, indent=2) + "\n")
        for row in report["candidates"]:
            print(f'{row["candidate"]}: {row["matching_units"]}/{len(report["requested_units"])} RTL units match; '
                  f'{row["exclusive_exact_windows"]} exclusive disjoint exact windows (diagnostic)')
            for error in row["errors"]:
                print(f'  {error}')
        print(f'tptc: {report["status"]}; selected={report["selected"]!r}')
        print(report["warning"])
        return 0 if report["status"] == "unique_rtl_match" else 1

    return 0


if __name__ == "__main__":
    sys.exit(main())
