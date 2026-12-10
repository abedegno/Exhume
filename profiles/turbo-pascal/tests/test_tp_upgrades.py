"""Unit tests for Turbo Pascal Exhume upgrades:
  - tpgate.py --jobs parallel unit execution (verified equal to serial)
  - tpmatch.py adaptive Pass B padding fallback on Error 49 (all-units & selective transitive deps)
  - tprebuild.py DGROUP layout drift diagnosis
  - tprename.py CP437/EOL preservation, asm-safe wrapping, unit/kind scoping, collision & audit
"""
from __future__ import annotations

import argparse
import io
import os
import re
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stdout

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.normpath(os.path.join(HERE, "..", "tools"))
EXHUME = os.path.normpath(os.path.join(HERE, "..", "..", ".."))
for p in (TOOLS, HERE, os.path.join(EXHUME, "tools")):
    if p not in sys.path:
        sys.path.insert(0, p)

import test_tpmatch
import tpgate
import tpmap
import tpmatch
import tprebuild
import tprename
import tptc


class TestTpRename(unittest.TestCase):
    def test_lexer_skips_strings_and_comments(self):
        src = (
            "{ Keep ovl01_fn_0010 in comment }\r\n"
            "(* Keep ds1234 in paren comment *)\r\n"
            "procedure ovl01_fn_0010;\r\n"
            "begin\r\n"
            "  WriteLn('ovl01_fn_0010 ''ds1234'' \xB0\xB1');\r\n"
            "  ds1234 := OVL01_FN_0010 + ds1234;\r\n"
            "end;\r\n"
        )
        out, hits = tprename.replace_pascal_identifiers(
            src, {"ovl01_fn_0010": "DrawBanner", "ds1234": "UserCount"}
        )
        self.assertEqual(hits, 4)
        self.assertIn("{ Keep ovl01_fn_0010 in comment }", out)
        self.assertIn("(* Keep ds1234 in paren comment *)", out)
        self.assertIn("WriteLn('ovl01_fn_0010 ''ds1234'' \xB0\xB1');", out)
        self.assertIn("procedure DrawBanner;\r\n", out)
        self.assertIn("  UserCount := DrawBanner + UserCount;\r\n", out)

    def test_preserves_cp437_0x85_and_mixed_eols(self):
        # CP437 0x85 (à), 0x0C (form feed), and mixed CRLF/LF must survive untouched
        src = "WriteLn('\x85\x0c');\r\n  demo_fn_0001;\n"
        out, hits = tprename.replace_pascal_identifiers(src, {"demo_fn_0001": "RealProc"})
        self.assertEqual(hits, 1)
        wrapped, wcnt, uasm = tprename.wrap_long_pascal_lines(out, only_lines={1})
        self.assertEqual(wcnt, 0)
        self.assertEqual(uasm, [])
        self.assertEqual(wrapped, "WriteLn('\x85\x0c');\r\n  RealProc;\n")

    def test_wrap_only_changed_lines_and_skips_asm_blocks(self):
        untouched_long = "  Untouched(" + ", ".join(f"X{i}" for i in range(40)) + ");\r\n"
        changed_long = "  DoSomethingVeryLong(" + ", ".join(f"ParamName{i}" for i in range(12)) + ");\r\n"
        asm_long = "  asm\r\n    mov ax, 1; mov bx, 2; mov cx, 3; mov dx, 4; " + ("nop; " * 20) + "mov ax, 0\r\n  end;\r\n"
        src = untouched_long + changed_long + asm_long
        # Wrap only line 1 (changed_long) and line 3 (inside asm)
        wrapped, count, unwrapped_asm = tprename.wrap_long_pascal_lines(src, max_len=127, only_lines={1, 3})
        self.assertGreater(count, 0)
        self.assertEqual(unwrapped_asm, [4])
        lines = tprename._split_lines_preserving_eols(wrapped)
        # Untouched line 0 remains intact and >127 chars
        self.assertEqual(lines[0][0] + lines[0][1], untouched_long)
        # Inline asm line was NOT split mid-instruction
        self.assertTrue(any("mov ax, 1; mov bx, 2;" in ln and "mov ax, 0" in ln for ln, _ in lines))

    def test_collision_validation_checks_source_identifiers(self):
        entries = [
            tprename.RenameEntry("fn", "U", "ovl01_fn_0001", "begin"),
            tprename.RenameEntry("fn", "U", "ovl01_fn_0002", "ExistingProc"),
            tprename.RenameEntry("fn", "U", "ovl01_fn_0003", "LocalVarInSrc"),
            tprename.RenameEntry("global", "", "ds0010", "SameTarget"),
            tprename.RenameEntry("global", "", "ds0012", "sametarget"),
        ]
        errs = tprename.validate_renames(
            entries, {"existingproc"}, set(), {"u"}, source_identifiers={"localvarinsrc"}
        )
        self.assertGreaterEqual(len(errs), 4)
        self.assertTrue(any("LocalVarInSrc" in e for e in errs))

    def test_apply_honors_kind_and_unit_and_promotes_implicit_ds(self):
        tmp = tempfile.mkdtemp(prefix="exhume-tprename-")
        try:
            os.makedirs(os.path.join(tmp, "src"))
            os.makedirs(os.path.join(tmp, "re"))
            pas = (
                "unit DEMO;\r\ninterface\r\nvar ds01AB: Word;\r\n"
                "procedure demo_fn_0000;\r\nimplementation\r\n"
                "procedure demo_fn_0000; begin ds01AB := 1; WriteLn('\x85'); end;\r\nend.\r\n"
            )
            with open(os.path.join(tmp, "src", "DEMO.PAS"), "wb") as f:
                f.write(pas.encode("latin-1"))
            with open(os.path.join(tmp, "re", "units.toml"), "w", encoding="utf-8") as f:
                f.write('[[unit]]\nid = "DEMO"\nkind = "resident"\nsegment = 0x0010\nsize = 16\n')
            with open(os.path.join(tmp, "re", "symbols.toml"), "w", encoding="utf-8") as f:
                f.write(
                    '[[symbol]]\nunit = "DEMO"\nname = "demo_fn_0000"\n'
                    'offset = 0x0000\nsize = 8\nstatus = "L2"\n\n'
                    '[[symbol]]\nunit = "OTHER"\nname = "demo_fn_0000"\n'
                    'offset = 0x0000\nsize = 8\nstatus = "L2"\n'
                )
            with open(os.path.join(tmp, "re", "dseg.toml"), "w", encoding="utf-8") as f:
                f.write("# empty initially\n")

            s = tptc.Settings(
                name="demo",
                root=tmp,
                src=os.path.join(tmp, "src"),
                build=os.path.join(tmp, "build"),
                matched=os.path.join(tmp, "matched.txt"),
                exe_path=None, packed_exe=None, ovr_path=None, dgroup_para=None,
                toolchain_home=None, compiler="TPC", default_opts="", detailed_opts="",
                tasm_command="", tasm_opts="", program="DEMO", globals_unit="",
                units_file=os.path.join(tmp, "re", "units.toml"),
                symbols_file=os.path.join(tmp, "re", "symbols.toml"),
                dseg_file=os.path.join(tmp, "re", "dseg.toml"),
                rtl_units=(), data_pad=64, code_pad_procs=1,
            )
            entries = [
                tprename.RenameEntry("fn", "DEMO", "demo_fn_0000", "InitDemo", "donor", "matched"),
                tprename.RenameEntry("global", "", "ds01AB", "DemoFlags", "donor", "implicit ds"),
            ]
            stats = tprename.apply_renames(s, entries, write_docs=True)
            self.assertEqual(stats["dseg_promoted"], 1)
            self.assertTrue(os.path.exists(os.path.join(tmp, "docs", "RENAME_PROVENANCE.md")))

            # CP437 0x85 preserved verbatim
            with open(os.path.join(tmp, "src", "DEMO.PAS"), "rb") as f:
                raw_after = f.read()
            self.assertIn(b"'\x85'", raw_after)

            # Unit scoping: DEMO updated to InitDemo, OTHER untouched
            syms = tpmap.load_symbols(s.symbols_file)
            by_u = {x.unit: x.name for x in syms}
            self.assertEqual(by_u["DEMO"], "InitDemo")
            self.assertEqual(by_u["OTHER"], "demo_fn_0000")

            dsegs = tpmap.load_dseg(s.dseg_file)
            self.assertEqual([(g.offset, g.name) for g in dsegs], [(0x01AB, "DemoFlags")])
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class TestAdaptivePassBAndParallelGate(unittest.TestCase):
    def test_adaptive_pad_schedule_clamps_to_initial(self):
        sched = tpmatch._adaptive_pad_schedule(64)
        self.assertEqual(sched[0], (64, False))
        self.assertIn((32, False), sched)
        self.assertIn((2, False), sched)
        self.assertTrue(any(sel for _, sel in sched))

        sched_one = tpmatch._adaptive_pad_schedule(1)
        self.assertTrue(all(p <= 1 for p, _ in sched_one))
        self.assertEqual(sched_one, [(1, False), (1, True)])

    def test_transitive_unit_deps_ignores_braces_in_strings(self):
        tmp = tempfile.mkdtemp(prefix="exhume-tp-deps-")
        try:
            with open(os.path.join(tmp, "A.PAS"), "w", encoding="latin-1") as f:
                f.write("unit A; interface uses B; implementation const s = '{'; uses C; end.\n")
            with open(os.path.join(tmp, "B.PAS"), "w", encoding="latin-1") as f:
                f.write("unit B; interface implementation end.\n")
            with open(os.path.join(tmp, "C.PAS"), "w", encoding="latin-1") as f:
                f.write("unit C; interface implementation end.\n")
            with open(os.path.join(tmp, "UNREL.PAS"), "w", encoding="latin-1") as f:
                f.write("unit UNREL; interface implementation end.\n")
            deps = tpmatch._transitive_unit_deps(tmp, "A")
            self.assertEqual(deps, {"A", "B", "C"})
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_pass_b_error49_reaches_selective_fallback_and_records_note(self):
        tmp = tempfile.mkdtemp(prefix="exhume-tp-err49-")
        try:
            _cfg, s, _meta = test_tpmatch.make_synthetic_project(tmp)
            # Add an unrelated unit UNREL.PAS that is NOT imported by RES00
            with open(os.path.join(s.src, "UNREL.PAS"), "w", encoding="latin-1") as f:
                f.write("unit UNREL;\ninterface\nvar UnrelX: Word;\nimplementation\nend.\n")
            base_runner = test_tpmatch.make_fake_tpc_runner()
            attempts: list[tuple[int, bool]] = []

            def selective_only_runner(out_dir, main_dos, files_map, opts, need_ovr):
                if "pass_b" in out_dir:
                    with open(files_map["RES00.PAS"], encoding="latin-1") as f:
                        m_r = re.search(r"__exhume_pad_res00:\s*array\[0\.\.(\d+)\]", f.read())
                    with open(files_map["UNREL.PAS"], encoding="latin-1") as f:
                        unrel_padded = "__exhume_pad_unrel" in f.read()
                    pad = int(m_r.group(1)) + 1 if m_r else 0
                    attempts.append((pad, unrel_padded))
                    # Fail with Error 49 until UNREL.PAS is unpadded (selective transitive mode)
                    if unrel_padded:
                        return tptc.CompileResult(
                            ok=False, exe_path=None, map_path=None, ovr_path=None,
                            log="MATCHDRV.PAS(1): Error 49: Data segment too large.",
                        )
                return base_runner(out_dir, main_dos, files_map, opts, need_ovr)

            tc = tptc.Toolchain(s, runner=selective_only_runner)
            ctx = tpmatch.load_target_context(s)
            res00 = next(u for u in ctx.units if u.id == "RES00")
            res = tpmatch.match_unit(tc, ctx, res00)
            self.assertTrue(res.ok)
            self.assertTrue(any(not u_pad for _, u_pad in attempts))
            self.assertTrue(any("transitive-deps" in n for n in res.pass_b_notes))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_parallel_gate_matches_serial_totals(self):
        tmp = tempfile.mkdtemp(prefix="exhume-tp-jobs-")
        try:
            _cfg, s, _meta = test_tpmatch.make_synthetic_project(tmp)
            tc = tptc.Toolchain(s, runner=test_tpmatch.make_fake_tpc_runner())

            def _run(jobs: int) -> tuple[int, str]:
                buf = io.StringIO()
                args = argparse.Namespace(
                    all=True, fast=True, no_build=False, units=None,
                    include_wip=False, fail_test=True, exact=False, jobs=jobs, verbose=False,
                )
                with redirect_stdout(buf):
                    rc = tpgate.run_gate(tc, s, args)
                # Strip timing so output lines can be compared directly
                norm = re.sub(r"in \d+\.\d+s", "in Ts", buf.getvalue())
                return rc, norm

            rc1, out1 = _run(1)
            rc2, out2 = _run(2)
            self.assertEqual(rc1, 0)
            self.assertEqual(rc2, 0)
            self.assertEqual(out1, out2)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class TestDgroupDiagnose(unittest.TestCase):
    def test_diagnose_dgroup_layout_detects_shift_and_missing(self):
        map_text = (
            " Start  Stop   Length Name                   Class\n"
            " 00000H 000FFH 00100H MAIN                   CODE\n"
            " 00100H 002FFH 00200H DATA                   DATA\n\n"
            "  Address         Publics by Value\n"
            " 0010:0000       FirstVar\n"
            " 0010:0014       ShiftedVar\n"
        )
        dsegs = [
            tpmap.DSegEntry(offset=0x0000, name="FirstVar", size=4),
            tpmap.DSegEntry(offset=0x0010, name="ShiftedVar", size=2),
            tpmap.DSegEntry(offset=0x0020, name="MissingVar", size=2),
        ]
        diffs = tprebuild.diagnose_dgroup_layout(map_text, dsegs)
        self.assertEqual(len(diffs), 2)
        self.assertEqual((diffs[0].name, diffs[0].delta), ("ShiftedVar", +4))
        self.assertEqual((diffs[1].name, diffs[1].rebuilt_offset), ("MissingVar", None))


if __name__ == "__main__":
    unittest.main()
