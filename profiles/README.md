# Toolchain profiles

A profile is what is true of one compiler, assembler and linker rather than of one game. Each lives in its own directory:

- `profile.toml`: what the tools read. Build command lines (`{opts}`, `{file}`), default switches, the code segment class, the public name prefix and length limit, build-log patterns, library-name patterns for symbols.tsv, the linker's call rewrite, the far return byte, fingerprint strings and the DGROUP anchor, expected MD5s of the executables, and whether staged sources and headers need CRLF line ends (`[stage] crlf`).
- `compiler.md`, `assembler.md`, `linker.md`: what matching taught about each tool, with the evidence.
- Profile-specific tools and setup scripts (for Borland: `bssorder.py`, `setup-tc.sh`, `setup-tasm.sh`).

A project names its profile in exhume.toml (`[toolchain] profile`).

## borland-tc101

Turbo C++ 1.01, Turbo Assembler 2.0, Turbo Link 3.01 and the VROOMM overlay manager. Learned on Ultima Underworld II. Complete for the medium model with overlays; other memory models are untested.

## borland-tc100

Turbo C++ 1.00, and how to recognise and model a Borland compiler that was never sold. Learned on TDUMP and the Turbo Debugger family, all byte-identical. `compiler.md` holds only what differs from Turbo C++ 1.01, with notes on Turbo C 2.01.

## borland-bc20

Borland C++ 2.0, Turbo Assembler 2.51 and Turbo Link 4.0. Learned on Borland's own tools (BCC, TLINK, TASM, the IDE and the utilities), rebuilt from source in borland-reborn. `compiler.md` starts with the rules and a table that tells the releases from 1988 to 1991 apart, and keeps the long recovery log after them; `linker.md` and `assembler.md` add to borland-tc101's.

## borland-tc20

Turbo C 2.0, Microsoft Macro Assembler 3.00 and Turbo Link 2.0, the tools Ultima VI (GAME.EXE, U.EXE, END.EXE, 1990) was built with, as u6-decompiled rebuilds all three byte-identical. So far only the compile and assemble steps are proven: through tools/build.py, in emu2 and in DOSBox-X, three of GAME.EXE's C files (objcmd.c the largest) and four of its MASM modules gave objects byte-identical to that project's own DOSBox build, and two of U.EXE's C files the same once the source time Turbo C records is the same. MASM 3.00 is driven as `MASM /Mx FILE;`; Turbo C 2.0 needs CRLF line ends (`[stage] crlf`) and records each header's path and time in the object, so a project reproducing an original build's `-I` spelling sets `[toolchain] c_command`. Matching, verification and the link have not been run on this profile; `compiler.md` holds what was established and nothing more.

## armcc5

Arm Compiler 5 (armcc 5.06, armasm, armlink, fromelf) from Keil MDK, for Cortex-M firmware, run as
MDK-Lite (no licence; a 32 KB link limit, which the whole-image gate works around by linking in
pieces) under Wine, in Docker or on the host. Learned on a Cortex-M3 firmware of about 500
functions: every function matched in C, the image rebuilt byte-identical from its pieces, its const
data, region table and compressed RW data; then a second, built at `-O0` without
`--split_sections` with the standard C library, drafted from the image by `tools/o0c.py` and
rebuilt byte for byte, one of its files (over the Lite link limit) proved by object placement
(`tools/objplace.py`). The tools read Intel HEX update files and ELF objects;
`compiler.md` and `linker.md` hold what matching taught, `match-brief.md` is the brief for matching
agents. Beyond the bytes: differential tests, a Cortex-M system emulator and an open-toolchain
build (docs/firmware-testing.md, skills/firmware-verify).

Next for this family: other armcc 5 updates (each update changes code generation: pin the exact
build first), Arm Compiler 6 (armclang, LLVM-based: a different profile), and GCC for Arm
(arm-none-eabi-gcc; the profile's open-toolchain build uses clang with GNU ld for testing).

## ti-c2000

TI's C2000 code generation tools (cl2000, lnk2000, hex2000, with ofd2000, dis2000 and ar2000) for
the C28x with the FPU, COFF ABI. The compiler is TI's Windows build under Wine (every version
from TI's public download server), and the object tools come from a native macOS or Linux build
(18.12 and later). Learned on a TMS320F2806x firmware: every word of the image rebuilt from
source, with no blobs, every function in C except a few that were assembly in the original. The
tools (`profiles/ti-c2000/tools/`) read the project's config: the toolchain runner, Wine job
prefixes and object reader (`c28tc.py`), the map (`c28map.py`), disassembly through a patched
placeholder object (`c28disasm.py`), per-function matching by linking each source at its real
addresses (`c28match.py`), the whole-image gate (`c28gate.py`), the `.ebss` order solver
(`c28ebss.py`), the runtime-library fingerprint (`c28libfp.py`) and a batch search for one
function's variants (`c28batch.py`). `compiler.md` and `linker.md` hold what matching taught,
`match-brief.md` is the brief for matching agents, and `ghidra.md` is how to read a bare image in
Ghidra before matching. Its tests run without the toolchain; the
integration tests build a synthetic firmware with TI's compiler when one is named in the
environment (`profiles/ti-c2000/tests/synth.py`).

Next for this family: EABI (from 18.12; other section names and an ELF object reader), the CLA
compiler, and the C2000 parts without the FPU (`rts2800_ml.lib`).

## watcom

[Watcom C32 / OMF32 / LE](watcom/README.md), with DOSBox-X builds, complete declared-module verification, typed fixups, private symbol scope and a project-owned exact-link command. The callable function matcher supports focused work; the CLI proves complete modules. LE is supported, LX is not. Full-file identity and complete source coverage are separate claims. Historical compiler media and libraries remain user supplied. See the [generic config and manifest](watcom/examples/exhume.toml).

## tasm31 (assembler component)

[Turbo Assembler 3.1](tasm31/assembler.md) can be selected per assembly module alongside Watcom C/WASM or MASM. It selects no C compiler, linker or extender. Its setup verifies user-supplied media and extracts local tools; no proprietary binaries are bundled.

## golang-180

Go 1.8.0 (`gc`, `linux/amd64`, GOPATH mode, `CGO_ENABLED=0`, `-gcflags "-trimpath=/build"`, `-ldflags "-s -w"`), run via Docker (`golang:1.8.0`) or a local `GOROOT`. Learned on a stripped, statically linked Go 1.8.0 server binary (`store/fs` + `store/errors` 32/32 recovered from their upstream open-source commit; hand-decompiled `applib/crypto` 17/17 functions, 10,432 bytes, 0 unmasked byte diffs). Its tools (`profiles/golang-180/tools/`) include the toolchain runner and pure-Python ELF/`.gopclntab` fingerprinter (`gotc.py`), `.gopclntab` mapper and line-numbered Go skeleton generator (`gomap.py`), per-unit matcher verifying both normalized disassembly + exact `file:line` table and raw bytes with PC-relative displacements masked (`gomatch.py`), whole-project gate with mutation `--fail-test` (`gogate.py`), merge recorder (`gomerge.py`), stack-slot mapper for Go 1.8's alphabetical variable layout (`goslotmap.py`), and batch variant/coordinate-descent searcher (`gobatch.py`), backed by bundled Go helpers (`tools/go/gocmp`, `tools/go/gofuncs`). For functions that are the right size and differ only in load order there are a random and exhaustive search over edits that emit no code (`gorandperm.py`), scoring from one package's object file (`gofast.py`), a trace of the compiler's value-ID allocator (`gotrace.py`), a search for a wanted load order of one call's results (`goordergoal.py`), scoring against two releases built by two Go versions (`godual.py`), a comparison of two releases' function line ranges that shows which source files the vendor changed (`gomoved.py`), a reader for the inlining tree of Go 1.9+ binaries (`goinltree.py`) and a builder for host-native compilers on arm64 machines (`gonative.py`). The whole first-party code of that server binary (842 functions, 462,096 bytes) matches with them. `compiler.md`, `linker.md`, and `match-brief.md` record what matching taught.

## golang-modern

[Go 1.20 and later](golang-modern/README.md) (tested on Go 1.26, non-PIE linux/amd64 ELF) has a binary reader, a function comparator with a side-by-side diff, a gate that keeps a status file, a type recoverer and a skeleton writer that puts every function on its original line, and it leaves the build itself to the project.

## turbo-pascal

[Borland Turbo Pascal / Borland Pascal (TP 4.0–7.0 / BP 7.0)](turbo-pascal/README.md) for 16-bit DOS, run headlessly through Exhume's `tools/dosrun.mjs` (emu2, DOSBox-X, DOSBox Staging, or js-dos). Handles standard DOS MZ executables, Microsoft EXEPACK unpacking, Borland `FBOV` overlays (both separate `.OVR` and appended), Borland `.MAP` files, and external `{$L}` TASM modules. Because `TPC.EXE` compiles `.PAS` units into proprietary `.TPU` files and links directly with its built-in smart linker rather than emitting OMF `.OBJ` files, matching dispatches via `object_model = "linked-image"` to `profiles/turbo-pascal/tools/`: `tpimage.py` (MZ/EXEPACK/`FBOV`/init-chain inspection), `tpx86.py` (pure-Python 16-bit x86 operand decoder with optional `iced-x86` NASM disassembly), `tpmap.py` (`.MAP` parser, TOML registries, bootstrapper, and `.PAS` skeleton generator), `tpdonor.py` (string-literal donor matcher across reference Pascal trees), `tptc.py` (`TPC`/`TASM` runner and `TURBO.TPL` RTL version pinner), `tpmatch.py` (two-pass layout-padding matcher with adaptive `Error 49` DGROUP-overflow fallback proving constants, DGROUP globals, calls, pre-entry literal pools, and nested routines), `tpmerge.py` (unit acceptance), `tprebuild.py` (full-program EXE + OVR exact comparison + `--dgroup-diff` layout diagnosis), `tprename.py` (CP437/CRLF-preserving, TP7-127-char-safe lexer-aware renamer and placeholder auditor), and `tpgate.py` (incremental & `--jobs N` parallel gate with `--fail-test`). `compiler.md`, `linker.md`, and `match-brief.md` document the ABI, overlay format, and matching loop. Historical compiler media and target binaries remain user-supplied. See the [starter project templates](turbo-pascal/examples/exhume.toml).

The Pascal profile also includes compiler/support-file hash locks, a BINOBJ-compatible
object generator, multi-unit compiler probe reports and portable layout/palette
contracts. See its [recovery notes](turbo-pascal/recovery-notes.md),
[Free Pascal/Wasm companion](turbo-pascal/porting.md) and the
[Vampyr case study](../docs/case-study-vampyr.md).

## flash-avm1

[Flash8 / AVM1](flash-avm1/README.md), a measured SWF8 FWS/CWS reader, passive-asset
linker, project-owned staged publisher runner and literal whole-file gate. A small
optional Flash8/Wine JSFL publisher supports owned AS2 timeline source. Exact and
editable paths share semantic symbol/timeline bindings instead of original action
hashes; identical actions remain independently editable. Full source coverage and
live runtime behavior are separate unproven claims. No application assets, SDK,
compiler or Flash runtime is bundled. Flex/AS3 and newer SWF formats are unsupported.

## jvm-classic

[Classic JVM](jvm-classic/README.md): pinned historical javac/ECJ source compilation,
raw class and complete classic-JAR gates, editable builds and candidate-only native
source-line reconstruction. Measured with Java5/6 compilers and a modern launcher
host. Compiler/platform/runtime inputs remain project-supplied. Source coverage and
live behavior are separate unproven claims. [Historical Jar Jar/JiBX steps](jvm-classic/historical-steps.md)
preserve before/after classes and declared ownership. [Deployment graphs](jvm-classic/deployment-graphs.md)
build fresh transitive source dependencies and explicit nested JAR/WAR/EAR members. See [the example manifest](jvm-classic/examples/java.json).

## Profiles that would come naturally next (not written)

- **Borland C++ 3.x.** The nearest neighbour of borland-bc20: same object format, same linker family and overlay manager, much of compiler.md likely to carry over but every rule to be re-proven (the `_BSS` hash and public order in particular).
- **Microsoft C 5.1 to 7.0 and MASM 5.1/6.0 with LINK.** The other large DOS family. Different runtime strings, `_TEXT` naming and frame habits, its own overlay scheme (MOVE in 7.0 or the older static overlays), no FBOV. MASM 5.1 is also single-pass, and some of UW2's overlay manager code looks MASM-assembled, so assembler.md's padding rules are the place to start telling them apart.
- **Broader Watcom/Open Watcom and LX support.** Extend the measured OMF32/LE profile above with independently tested releases and formats. Current LE support does not imply LX support.
- **DJGPP (GCC for DOS, COFF in a stub EXE).** Matching GCC means pinning the exact GCC and binutils versions and flags; register allocation is far less predictable than Turbo C's.

Each needs its own fingerprint strings, build commands, log patterns, object-format support where it is not OMF, and its compiler.md written from matched code, not from documentation.
