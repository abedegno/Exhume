"""End-to-end two-pass layout-padding matcher and RTL pinning tests (zero proprietary binaries)."""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
import textwrap
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

EXHUME = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
TESTS = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.normpath(os.path.join(TESTS, "..", "tools"))
for p in (TESTS, TOOLS, os.path.join(EXHUME, "tools")):
    if p not in sys.path:
        sys.path.insert(0, p)

import config
import synthetic_tp
import tpimage
import tpmap
import tpmatch
import tptc


def make_synthetic_project(tmp_dir: str) -> tuple[config.Config, tptc.Settings, dict]:
    """Create a complete synthetic Turbo Pascal Exhume project on disk."""
    os.makedirs(os.path.join(tmp_dir, "original"), exist_ok=True)
    os.makedirs(os.path.join(tmp_dir, "re"), exist_ok=True)
    os.makedirs(os.path.join(tmp_dir, "src"), exist_ok=True)

    exe, ovr, _map, meta = synthetic_tp.make_synthetic_tp_program(append_fbov=False)
    with open(os.path.join(tmp_dir, "original", "GAME.EXE"), "wb") as f:
        f.write(exe)
    with open(os.path.join(tmp_dir, "original", "GAME.OVR"), "wb") as f:
        f.write(ovr)

    cfg_path = os.path.join(tmp_dir, "exhume.toml")
    with open(cfg_path, "w", encoding="utf-8") as f:
        f.write(textwrap.dedent(f"""\
        [project]
        name = "synth-tp"
        root = "."
        src = "src"
        matched = "matched.txt"
        build = "build"

        [binary]
        exe = "original/GAME.EXE"
        ovr = "original/GAME.OVR"
        dgroup_para = 0x{meta['dgroup_para']:04X}

        [toolchain]
        profile = "turbo-pascal"
        opts = "/B /GS /GP"

        [pascal]
        program = "MAIN"
        globals_unit = "GLOBALS"
        units_file = "re/units.toml"
        symbols_file = "re/symbols.toml"
        dseg_file = "re/dseg.toml"
        data_pad = 64
        code_pad_procs = 1
    """))

    units = [
        tpmap.UnitEntry("MAIN", "program", meta["main_para"], 0x10, "MAIN.PAS", init_offset=0),
        tpmap.UnitEntry("RES00", "resident", meta["res00_para"], meta["res00_size"], "RES00.PAS", init_offset=meta["res00_init_off"]),
        tpmap.UnitEntry("OVL00", "overlay", meta["ovl_stub_para"], meta["ovl_size"], "OVL00.PAS", overlay_index=0),
        tpmap.UnitEntry("SYSTEM", "rtl", meta["sys_para"], meta["sys_size"], "", init_offset=0),
    ]
    symbols = [
        tpmap.SymbolEntry("RES00", "AddScore", meta["addscore_off"], meta["addscore_size"], "L0", "procedure AddScore;"),
        tpmap.SymbolEntry("RES00", "Helper", meta["helper_off"], meta["helper_size"], "L0", "procedure Helper;"),
        tpmap.SymbolEntry("OVL00", "DoWork", 0x0000, meta["ovl_size"], "L0", "procedure DoWork;", stub_offset=0x0020),
    ]
    dseg = [
        tpmap.DSegEntry(meta["g_score_off"], "gScore", "Word", 2, "GLOBALS"),
        tpmap.DSegEntry(meta["g_count_off"], "gCount", "Word", 2, "GLOBALS"),
    ]
    tpmap.save_units(os.path.join(tmp_dir, "re", "units.toml"), units)
    tpmap.save_symbols(os.path.join(tmp_dir, "re", "symbols.toml"), symbols)
    tpmap.save_dseg(os.path.join(tmp_dir, "re", "dseg.toml"), dseg)

    with open(os.path.join(tmp_dir, "src", "GLOBALS.PAS"), "w", encoding="utf-8") as f:
        f.write("unit GLOBALS;\ninterface\nvar\n  gScore: Word;\n  gCount: Word;\n  gAliasScore: Word absolute gScore;\nimplementation\nend.\n")
    with open(os.path.join(tmp_dir, "src", "RES00.PAS"), "w", encoding="utf-8") as f:
        f.write(
            "unit RES00;\ninterface\nuses GLOBALS, OVL00;\nprocedure AddScore;\nprocedure Helper;\nimplementation\n"
            "procedure AddScore;\nbegin\nend;\nprocedure Helper;\nbegin\nend;\nend.\n"
        )
    with open(os.path.join(tmp_dir, "src", "OVL00.PAS"), "w", encoding="utf-8") as f:
        f.write(
            "{$O+,F+}\nunit OVL00;\ninterface\nuses GLOBALS;\nprocedure DoWork;\nimplementation\n"
            "procedure DoWork;\nbegin\nend;\nend.\n"
        )
    with open(os.path.join(tmp_dir, "src", "MAIN.PAS"), "w", encoding="utf-8") as f:
        f.write("program MAIN;\nuses Overlay, GLOBALS, RES00, OVL00;\n{$O OVL00}\nbegin\n  AddScore;\nend.\n")

    cfg = config.load(cfg_path)
    return cfg, tptc.Settings.from_config(cfg), meta


def make_fake_tpc_runner(*, mutate_const=False, wrong_global=False, mutate_pool=False, base_data_shift=16):
    """Return a deterministic fake TPC runner simulating Pass A (shifted) and Pass B (padded)."""
    def _runner(out_dir: str, main_dos: str, files_map: dict[str, str], opts: str, need_ovr: bool):
        _ = opts
        stem = os.path.splitext(main_dos)[0]
        # Detect Pass B by checking whether padded source contains __exhume_pad_
        is_pass_b = False
        for name, path in files_map.items():
            if name.endswith(".PAS"):
                with open(path, encoding="latin-1") as f:
                    if "__exhume_pad_" in f.read():
                        is_pass_b = True
                        break
        is_rebuild = (stem == "MAIN")
        dshift = 0 if is_rebuild else (base_data_shift + (64 if is_pass_b else 0))
        cshift = 0 if is_rebuild else (16 if is_pass_b else 0)
        exe, ovr, map_text, _meta = synthetic_tp.make_synthetic_tp_program(
            append_fbov=False,
            data_shift=dshift,
            code_shift=cshift,
            mutate_const=mutate_const,
            wrong_global=wrong_global,
            mutate_pool=mutate_pool,
        )
        exe_p = os.path.join(out_dir, f"{stem}.EXE")
        map_p = os.path.join(out_dir, f"{stem}.MAP")
        ovr_p = os.path.join(out_dir, f"{stem}.OVR") if (need_ovr and ovr is not None) else None
        with open(exe_p, "wb") as f:
            f.write(exe)
        with open(map_p, "w", encoding="utf-8") as f:
            f.write(map_text)
        if ovr_p and ovr is not None:
            with open(ovr_p, "wb") as f:
                f.write(ovr)
        return tptc.CompileResult(
            ok=True,
            exe_path=exe_p,
            map_path=map_p,
            ovr_path=ovr_p,
            log="42 lines, 256 bytes code, 256 bytes data.\n",
        )
    return _runner


class TPMatchTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="exhume-tp-match-")
        self.cfg, self.s, self.meta = make_synthetic_project(self.tmp)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_exact_match_resident_and_overlay_with_nested_and_pool(self):
        ctx = tpmatch.load_target_context(self.s)
        tc = tptc.Toolchain(self.s, runner=make_fake_tpc_runner())

        res_u = ctx.unit_by_id["RES00"]
        res = tpmatch.match_unit(tc, ctx, res_u)
        self.assertTrue(res.ok, [(r.name, r.diffs) for r in res.routines])
        self.assertEqual(res.matched_count, 2)
        self.assertTrue(res.whole_unit_matched)
        add_r = next(r for r in res.routines if r.name == "AddScore")
        self.assertEqual(add_r.nested_matched, 1)
        self.assertEqual(add_r.pool_bytes, 3 + 6)  # 3B string literal + 6B nested routine

        ovl_u = ctx.unit_by_id["OVL00"]
        res_ovl = tpmatch.match_unit(tc, ctx, ovl_u)
        self.assertTrue(res_ovl.ok, [(r.name, r.diffs) for r in res_ovl.routines])
        self.assertEqual(res_ovl.matched_count, 1)
        self.assertTrue(res_ovl.whole_unit_matched)

    def test_rejects_wrong_constant_immediate(self):
        ctx = tpmatch.load_target_context(self.s)
        tc = tptc.Toolchain(self.s, runner=make_fake_tpc_runner(mutate_const=True))
        res = tpmatch.match_unit(tc, ctx, ctx.unit_by_id["RES00"])
        self.assertFalse(res.ok)
        add_r = next(r for r in res.routines if r.name == "AddScore")
        self.assertFalse(add_r.matched)
        self.assertTrue(any(d.kind == "const" for d in add_r.diffs), add_r.diffs)

    def test_resident_overlay_import_survives_without_an_overlay_file(self):
        compiler = Path(self.tmp, "TPC.EXE")
        compiler.touch()
        ctx = tpmatch.load_target_context(self.s)
        self.s.toolchain_home = self.tmp
        run_tpc = make_fake_tpc_runner()

        def compile_without_overlay(cmd, **_kwargs):
            out_dir = cmd[2]
            files = {}
            for flag, arg in zip(cmd, cmd[1:]):
                if flag == "-f":
                    path, name = arg.rsplit("=", 1)
                    files[name] = path
            self.assertIn("MATCHDRV.OVR", cmd)
            result = run_tpc(out_dir, "MATCHDRV.PAS", files, "", False)
            Path(out_dir, "RUN.LOG").write_text(result.log)
            return tptc.subprocess.CompletedProcess(cmd, 0, "", "")

        with patch.object(tptc.subprocess, "run", side_effect=compile_without_overlay):
            matched = tpmatch.match_unit(tptc.Toolchain(self.s), ctx, ctx.unit_by_id["RES00"])

        self.assertTrue(matched.whole_unit_matched)

    def test_moved_vmt_operand_requires_matching_table_bytes(self):
        ctx = tpmatch.load_target_context(self.s)
        exe, _, map_text, _ = synthetic_tp.make_synthetic_tp_program(append_fbov=False, data_shift=16)
        candidate = tpimage.MZImage.parse(exe)
        candidate_map = tpmap.MapFile.parse(map_text)
        original_offset, candidate_offset = 0x70, 0x90
        table = bytes.fromhex("12 00 ee ff 00 00 00 00 ac 03 01 00")
        ctx.dseg.append(tpmap.DSegEntry(original_offset, "TStream", "", len(table), "OBJECTS"))

        def with_table(image, linear_offset, value):
            data = bytearray(image.image)
            data[linear_offset:linear_offset + len(value)] = value
            return replace(image, image=bytes(data))

        ctx.mz = with_table(ctx.mz, self.s.dgroup_para * 16 + original_offset, table)
        candidate_address = candidate_map.data_segment().start + candidate_offset
        candidate = with_table(candidate, candidate_address, table)
        operands = dict(map_a=candidate_map, map_b=None, target_ctx=ctx,
                        val_a=candidate_offset, val_b=candidate_offset + 64, val_o=original_offset,
                        unit_id="RES00", data_pub_shifts=None, allow_negative=False, allow_vmt=True)

        self.assertTrue(tpmatch._match_dgroup_offset(cand_a_mz=candidate, **operands))
        mutated = with_table(candidate, candidate_address + 8, b"\xad")
        self.assertFalse(tpmatch._match_dgroup_offset(cand_a_mz=mutated, **operands))

    def test_rejects_wrong_dgroup_global(self):
        ctx = tpmatch.load_target_context(self.s)
        tc = tptc.Toolchain(self.s, runner=make_fake_tpc_runner(wrong_global=True))
        res = tpmatch.match_unit(tc, ctx, ctx.unit_by_id["RES00"])
        self.assertFalse(res.ok)
        add_r = next(r for r in res.routines if r.name == "AddScore")
        self.assertTrue(any(d.kind == "global" for d in add_r.diffs), add_r.diffs)

    def test_rejects_wrong_literal_pool_bytes(self):
        ctx = tpmatch.load_target_context(self.s)
        tc = tptc.Toolchain(self.s, runner=make_fake_tpc_runner(mutate_pool=True))
        res = tpmatch.match_unit(tc, ctx, ctx.unit_by_id["RES00"])
        self.assertFalse(res.ok)
        add_r = next(r for r in res.routines if r.name == "AddScore")
        self.assertTrue(any(d.kind == "pool" for d in add_r.diffs), add_r.diffs)

    def test_absolute_alias_and_dsXXXX_resolution(self):
        ctx = tpmatch.load_target_context(self.s)
        self.assertEqual(ctx.resolve_dseg_offset("gAliasScore"), self.meta["g_score_off"])
        self.assertEqual(ctx.resolve_dseg_offset("ds01AB"), 0x01AB)

    def test_rtl_pinning_compare_rtl_unit(self):
        # Matching RTL unit with different DGROUP reloc word (0040 vs 0188), DS offset (0010 vs 0224, delta 0x0214),
        # and mov di, offset DGROUP_var shifting by the same delta (0052 vs 0266) -> 0 unexplained!
        code_a = b"\xb8\x40\x00\x8e\xd8\xa1\x10\x00\xbf\x52\x00\xcb\x00\x00"
        code_b = b"\xb8\x88\x01\x8e\xd8\xa1\x24\x02\xbf\x66\x02\xcb\x00\x00"
        r_ok = tptc.compare_rtl_unit(code_a, {1}, code_b, {1}, unit="SYSTEM")
        self.assertTrue(r_ok.matched)
        self.assertEqual(r_ok.reloc, 2)
        self.assertEqual(r_ok.data_ref, 4)
        self.assertEqual(r_ok.unexplained, 0)

        # Differing opcode/constant in another TP point release -> unexplained > 0!
        code_diff = b"\xb8\x88\x01\x8e\xd8\xa1\x24\x02\xbf\x66\x02\xc3\x00\x00"
        r_bad = tptc.compare_rtl_unit(code_a, {1}, code_diff, {1}, unit="SYSTEM")
        self.assertFalse(r_bad.matched)
        self.assertGreater(r_bad.unexplained, 0)

    def test_unit_qualified_dseg_and_negative_array_base(self):
        ctx = tpmatch.load_target_context(self.s)
        # Add two same-named globals in different units + an array global
        ctx.dseg.append(tpmap.DSegEntry(offset=0xF910, name="Input", pascal_type="Text", size=256, unit="SYSTEM"))
        ctx.dseg.append(tpmap.DSegEntry(offset=0x31BA, name="Input", pascal_type="AnyStr", size=256, unit="SUBS1"))
        ctx.dseg.append(tpmap.DSegEntry(offset=0x0548, name="LowercaseLetters", pascal_type="array['A'..'Z'] of Char", size=26, unit="OVL56"))
        ctx.__post_init__()
        self.assertEqual(ctx.resolve_dseg_offset("SYSTEM.Input"), 0xF910)
        self.assertEqual(ctx.resolve_dseg_offset("SUBS1.Input"), 0x31BA)

        # Negative-base 16-bit wrapped array lookup: LowercaseLetters at DS:0022 -> DS:0062, base - 0x41 = 0xFFE1 -> 0x0021
        map_a = tpmap.MapFile(
            segments=[tpmap.MapSegment(0x1000, 0x1FFF, 0x1000, "DATA", "DATA")],
            publics=[
                tpmap.MapPublic(0x0100, 0x0022, "OVL56.LowercaseLetters"),
                tpmap.MapPublic(0x0100, 0x5000, "SYSTEM.SaveInt75"),
            ],
        )
        map_b = tpmap.MapFile(
            segments=[tpmap.MapSegment(0x1000, 0x1FFF, 0x1000, "DATA", "DATA")],
            publics=[
                tpmap.MapPublic(0x0100, 0x0062, "OVL56.LowercaseLetters"),
                tpmap.MapPublic(0x0100, 0x5040, "SYSTEM.SaveInt75"),
            ],
        )
        # orig = (0x0548 - 0x41) = 0x0507 matches candA=0xFFE1, candB=0x0021
        self.assertTrue(
            tpmatch._match_dgroup_offset(
                map_a=map_a, map_b=map_b, target_ctx=ctx,
                val_a=0xFFE1, val_b=0x0021, val_o=0x0507, unit_id="OVL56",
            )
        )
        # Off-by-one original address must still be rejected
        self.assertFalse(
            tpmatch._match_dgroup_offset(
                map_a=map_a, map_b=map_b, target_ctx=ctx,
                val_a=0xFFE1, val_b=0x0021, val_o=0x0508, unit_id="OVL56",
            )
        )

    def test_inject_padding_skips_multiline_var_params(self):
        src = (
            "unit File6;\n"
            "interface\n"
            "procedure FigureSucc(a: integer;\n"
            "  var b: integer;\n"
            "  var c: longint);\n"
            "implementation\n"
            "procedure FigureSucc(a: integer; var b: integer; var c: longint); begin end;\n"
            "end.\n"
        )
        padded = tpmatch.inject_padding(src, "FILE6", data_pad=64)
        # Must NOT inject inside the parameter list; must inject after the procedure header before implementation
        impl_idx = padded.lower().index("implementation")
        proc_end = padded.index(");")
        pad_idx = padded.index("__exhume_pad_file6")
        self.assertGreater(pad_idx, proc_end)
        self.assertLess(pad_idx, impl_idx)


if __name__ == "__main__":
    unittest.main()
