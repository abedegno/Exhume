# Turbo Pascal / Borland Pascal Profile (`turbo-pascal`)

Reusable, multi-project Exhume profile for byte-matching decompilation of 16-bit DOS programs
compiled with **Borland Turbo Pascal 4.0–7.0** or **Borland Pascal 7.0** (`TPC.EXE` / `BPC.EXE`),
including programs using **Borland `FBOV` overlays** (separate `.OVR` or appended to `.EXE`),
**Microsoft EXEPACK** compression, and external `{$L}` TASM assembly modules.

Historical compiler binaries (`TPC.EXE`, `TURBO.TPL`, `TASM.EXE`) and target executables are
always supplied by the user and never committed to any repository.

## Quick start for a new project

1. Copy the starter templates from [`examples/`](examples/) into your project directory
   (`exhume.toml`, `re/units.toml`, `re/symbols.toml`, `re/dseg.toml`) and point
   `[binary] exe` (and optional `ovr`) at your target files and `[toolchain] home` at your
   user-supplied Turbo Pascal directory (`TPC.EXE` + `TURBO.TPL`).
2. Fingerprint the binary (and unpack if EXEPACK- or LZEXE-packed):
   ```sh
   python3 tools/fingerprint.py path/to/GAME.EXE
   # If Microsoft EXEPACK:
   python3 profiles/turbo-pascal/tools/tpimage.py unpack GAME.EXE original/GAME-UNPACK.EXE
   # Inspect init chain & overlays:
   python3 profiles/turbo-pascal/tools/tpimage.py inspect original/GAME-UNPACK.EXE original/GAME.OVR
   ```
3. Pin the exact compiler and `TURBO.TPL` point release by comparing compiled RTL units against
   the target executable:
   ```sh
   python3 profiles/turbo-pascal/tools/tptc.py probe --candidates ~/tc/tp55 ~/tc/tp60-90 ~/tc/tp60-91 ~/tc/tp70 --config exhume.toml
   ```
4. Bootstrap initial registries and `.PAS` unit skeletons:
   ```sh
   python3 profiles/turbo-pascal/tools/tpmap.py init --config exhume.toml
   python3 profiles/turbo-pascal/tools/tpmap.py skeleton --all --config exhume.toml
   ```
5. Match, accept, and gate using Exhume's standard commands:
   ```sh
   export EXHUME_CONFIG=path/to/exhume.toml
   python3 tools/match.py OVL00 --dis OVL00:ovl00_fn_0000
   python3 tools/match.py OVL00 -v
   python3 tools/merge.py OVL00
   python3 tools/gate.py check --fail-test
   python3 tools/gate.py exact
   ```

## How matching works without OMF `.OBJ` files

Unlike Turbo C (`borland-tc101`), `TPC.EXE` compiles `.PAS` units to proprietary `.TPU` files and
links them directly into an `.EXE` (and optional `.OVR`) using its built-in smart linker—there are
no standalone OMF `.OBJ` fixup records to mask.

`tpmatch.py` proves byte-level identity using a **two-pass layout-padding proof**:

1. **Pass A (Normal)**: generates a driver (`MATCHDRV.PAS`) referencing the unit's interface
   routines so the smart linker keeps them, compiles with `TPC /B /GS /GP`, and extracts the
   unit's code bytes, MZ/FBOV relocations, and `.MAP` symbols.
2. **Pass B (Padded)**: injects `data_pad` bytes into every unit's `var` section and a dummy
   padding procedure before the target unit's routines, then compiles again. On large programs
   near TP7's 64 KB DGROUP limit (`Error 49: Data segment too large`), `tpmatch.py`
   automatically retries Pass B with smaller padding strides and finally transitive-dependency
   padding, recording the fallback in `UnitMatchResult.pass_b_notes`.
3. **Strict operand classification**:
   - Any operand byte that **does not move** between Pass A and Pass B is a literal constant (or
     opcode/ModR/M/stack frame offset) and must match the target binary **byte-for-byte**.
   - Any operand that **moves** between Pass A and Pass B (or sits on an MZ/FBOV relocation) is
     proven to be an address field, and must resolve to the exact same DGROUP global (`+ delta`),
     routine symbol (near or far / overlay stub), pre-entry literal pool offset, or segment.
   - Pre-entry string/set literal pools are compared byte-for-byte; nested procedures (called via
     `push bp; push cs; call near`) inside the pre-entry region are matched recursively.

## Tools in this profile

- [`tools/tpimage.py`](tools/tpimage.py): pure-Python MZ parser, Microsoft EXEPACK unpacker,
  Borland `FBOV` overlay validator/extractor (separate `.OVR` and appended), and init-chain scanner.
- [`tools/tpx86.py`](tools/tpx86.py): pure-Python 16-bit 8086/286 instruction decoder and operand
  classifier (uses `iced-x86` for NASM disassembly when installed).
- [`tools/tpmap.py`](tools/tpmap.py): Borland `.MAP` parser, `units.toml` / `symbols.toml` /
  `dseg.toml` registry I/O, binary bootstrapper, and `.PAS` skeleton generator.
- [`tools/tpdonor.py`](tools/tpdonor.py): Pascal string-literal donor matcher across reference
  source trees to identify unit boundaries, routine names, and compiler directives.
- [`tools/tptc.py`](tools/tptc.py): `TPC.EXE` / `TASM.EXE` runner via Exhume's `tools/dosrun.mjs`,
  Pascal directive parser (`{ opts: }`, `{@stub}`, `{$I}`, `absolute`), and `TURBO.TPL` RTL pinner.
- [`tools/tpmatch.py`](tools/tpmatch.py): two-pass layout-padding matcher with adaptive Pass B
  `Error 49` fallback (dispatched by `tools/match.py`).
- [`tools/tpmerge.py`](tools/tpmerge.py): unit acceptance & L2 recording (dispatched by `tools/merge.py`).
- [`tools/tprebuild.py`](tools/tprebuild.py): full-program rebuild, exact EXE + OVR comparison,
  and `--dgroup-diff` DGROUP layout drift diagnosis (dispatched by `tools/gate.py exact`).
- [`tools/tprename.py`](tools/tprename.py): lexer-aware, CP437/CRLF-preserving, TP7-127-char-safe
  symbol/global renamer (`apply`) and placeholder auditor (`audit`).
- [`tools/tpgate.py`](tools/tpgate.py): incremental and parallel (`--jobs N`) whole-project gate
  with `--fail-test` mutation verification (dispatched by `tools/gate.py check`).

- [`tools/tpbinobj.py`](tools/tpbinobj.py): deterministic BINOBJ-compatible OMF wrapper
  for privately supplied BGI/data bytes, with optional expected output hash.
- [`tools/tplock.py`](tools/tplock.py): capture/verify compiler, external unit and
  driver hashes; optional `[pascal] toolchain_lock` is checked before cached gates.
- [`tools/tppalette.py`](tools/tppalette.py) and [`tools/tplayout.py`](tools/tplayout.py):
  original-driver EGALo palette oracle and synthetic Pascal record validation.

`tptc.py probe` also supports `--units SYSTEM CRT GRAPH`, a custom `--source`, and
`--json` evidence with explicit ambiguity/incomplete reporting. Diagnostic exact
windows never substitute for the strict matcher or the whole-program gate.

## Reference docs

- [`compiler.md`](compiler.md): Turbo Pascal code generation, calling convention, and switches.
- [`linker.md`](linker.md): built-in smart linker, MZ + `FBOV` overlay layout, and `.MAP` format.
- [`match-brief.md`](match-brief.md): concise operating brief for AI agents matching Pascal units.
- [`recovery-notes.md`](recovery-notes.md): toolchain identification/locks, BGI objects and readable overlapping records.
- [`porting.md`](porting.md): Pascal-specific native/Wasm port contracts and original-driver oracles.
- [Vampyr case study](../../docs/case-study-vampyr.md): complete TP 5.5 executable recovery and separately validated ports.

## Tests

All unit and synthetic integration tests run with stock Python 3 and zero proprietary files:

```sh
python3 -m unittest discover -s profiles/turbo-pascal/tests -t .
```
