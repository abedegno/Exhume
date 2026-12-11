# Turbo Pascal Compiler Notes (TP 4.0–7.0 / BP 7.0)

Code-generation characteristics of Borland's 16-bit single-pass Turbo Pascal compiler (`TPC.EXE` / `BPC.EXE`) relevant to byte-matching decompilation.

## Code generation model

- **Single-pass, non-optimizing across statements:** Turbo Pascal emits instructions straight from the AST in source order. A routine written in the matching Pascal compiles deterministically to the same bytes without fragile register-allocation games.
- **Routine ordering:** Procedures and functions inside a unit appear in the unit's code segment in the exact order they are defined in `implementation`.
- **Pre-entry literal pools:** String constants (`'hello'`) and constant sets (`[1..5]`) referenced by a routine are emitted inside the **code segment immediately before that routine's entry point**, addressed by `CS`-segment offset (`push cs; mov ax, offset lit` or `les di, ...`).
- **Nested routines:** Local procedures/functions declared inside a parent routine are also emitted in the parent's pre-entry region and invoked with a static-link sequence: `push bp; push cs; call near <nested>`.
- **Prologue & epilogue:**
  - Standard near/far frame: `push bp; mov bp, sp` (`55 8B EC`), optional `sub sp, N` (`83 EC N` / `81 EC NN NN`), epilogue `mov sp, bp; pop bp; ret [N]` (`8B E5 5D C2/C3`) or `retf [N]` (`CA/CB`).
  - Under `{$G+}` (286 instructions, TP 6.0+): `enter N, 0` (`C8 NN NN 00`) and `leave` (`C9`) replace manual frame setup/teardown, and `push imm16` (`68`) / `shl r, imm8` (`C1`) appear.

## Calling convention & ABI

- **Pascal calling convention:** Arguments are pushed **left-to-right** on the stack, and the **callee cleans the stack** with `ret N` (near) or `retf N` (far).
- **Near vs. far calls:**
  - `{$F-}` (default): intra-unit calls are `near` (`E8 rel16`, `ret N`); cross-unit calls and overlay routines are `far` (`9A off16 seg16`, `retf N`).
  - `{$F+}` (or overlay unit `{$O+,F+}`): all routines in the unit use far frames (`retf N`).
- **Return values:**
  - 8-bit (`Byte`, `Char`, `Boolean`, `ShortInt`): `AL`
  - 16-bit (`Word`, `Integer`): `AX`
  - 32-bit (`LongInt`, `Pointer`): `DX:AX` (`DX` = segment/high, `AX` = offset/low)
  - `Real` (6-byte Borland software float): `DX:BX:AX`
  - `String`: caller allocates temporary buffer on stack and passes hidden `var` pointer.
- **Data segment (`DGROUP`):** Global variables live in `DGROUP` addressed via `DS:[disp16]`. `DS` equals `SS` at runtime for normal programs. Variables declared with `V: T absolute W` alias `W`'s exact DS offset without allocating new storage.

## Compiler switches that visibly change machine code

Pin these early during fingerprinting by checking small routines:

| Switch | Meaning | Binary tell |
|---|---|---|
| `{$G+}` / `{$G-}` | 80286 instructions (TP 6.0+) | `enter`/`leave`, `push imm16` (`68`), multi-bit shifts (`C1`). |
| `{$R+}` / `{$R-}` | Range checking | Extra `cmp` + `call System.RangeCheck` around array indexing / assignments. |
| `{$S+}` / `{$S-}` | Stack overflow checking | `mov ax, N; call System.StackCheck` at routine entry. |
| `{$I+}` / `{$I-}` | I/O error checking | `call System.IOCheck` after every `Read`/`Write`/`Reset`/`Rewrite`. |
| `{$B+}` / `{$B-}` | Complete vs. short-circuit boolean eval | `{$B-}` (default) branches early on `and`/`or`; `{$B+}` evaluates all operands. |
| `{$F+}` / `{$F-}` | Force far calls | `retf` (`CB`/`CA`) on intra-unit procedures. |
| `{$O+}` / `{$O-}` | Overlay code generation | Unit compiles into an `FBOV` overlay segment with `INT 3Fh` stub thunks. |
| `{$A+}` / `{$A-}` | Word vs. byte variable alignment | Odd-sized globals aligned to even DGROUP offsets under `{$A+}`. |
| `{$N+}` / `{$E+}` | 8087 FPU / software 8087 emulator | `CD 34..3D` Borland 8087 emulator interrupts vs. `System` 6-byte `Real` calls. |

## Runtime library (`TURBO.TPL`)

Borland units are linked from `TURBO.TPL` and/or separately supplied `.TPU` files,
depending on the installation. In particular, Vampyr's TP 5.5 build requires a
separate `GRAPH.TPU` and a supplied `EGAVGA.BGI` driver. Do not decompile these
standard components as application code. Pin all required files, not only the
compiler executable and `TURBO.TPL`; use `tptc.py probe` to compare candidate
libraries, then prove the selected inputs with the full rebuild. See the
[recovery notes](recovery-notes.md) for smart-linking limits, complete locks and
BINOBJ-compatible graphics objects.
