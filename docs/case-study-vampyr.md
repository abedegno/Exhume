# Vampyr: a byte-exact Pascal recovery and modern ports

[Vampyr: The Talisman of Invocation](https://github.com/abedegno/vampyr) is Brian
Weston and Victor Shao's DOS game. Its lost application source was reconstructed
as readable Turbo Pascal, then ported separately to Free Pascal and WebAssembly.
The preservation target is the supplied version 2.0 executable and distribution.
This case study describes the v0.3.0 release, not a claim about every game version.

## What was proved

The recovered Turbo Pascal 5.5 source produces the complete **180,592-byte**
reference executable directly, without patching. Its SHA-256 is
`efcb03d74aa640742afbcdfdae4ac036ddd0a28d5f583e8cb25f6f534a579e95`.
The header and all **4,026 relocation entries** are identical. The Exhume gate
checks nine application code units, 92 registered routines and private code/pools
covering 136,153 bytes, and rejects a deliberate opcode mutation. The full-file
comparison covers the remaining linked runtime, driver and executable metadata.

The [rebuild proof](https://github.com/abedegno/vampyr/blob/v0.3.0/original/re/rebuild-proof.json),
[toolchain lock](https://github.com/abedegno/vampyr/blob/v0.3.0/original/toolchain.lock.json)
and [recovered source](https://github.com/abedegno/vampyr/tree/v0.3.0/original/src)
are public evidence. Compiler binaries, libraries, drivers and generated objects
are privately supplied. Exhume includes none of those bytes or the game assets.

## What improved the recovery

1. Runtime probes narrowed the compiler family but did not settle the version:
   CRT matched TP 5.0 and 5.5, and differently smart-linked SYSTEM/GRAPH code
   prevented whole-unit alignment in the initial small probes. Distinctive exact
   fragments supplied diagnostic evidence; the final full rebuild established
   that the selected TP 5.5 toolchain reproduces the reference.
2. GRAPH.TPU and EGAVGA.BGI were explicit locked inputs. A small host-side OMF
   writer recreated the BGI link object without distributing BINOBJ or the driver.
   Its output SHA-256 is
   `a9b7100aae53376b51bb300709b592837db0670bb39cc11db9321c5a9e813cac`.
3. Raw storage views became readable fields and tagless variant records, while
   retaining overlapping ranges used by the binary. The complete executable
   continued matching. Descriptive names and inferred comments are not the lost
   authors' original spelling; related builds support some naming inferences.
4. Original DOS driver probes resolved a palette bug in the ports. Using a
   350-line EGA decoder for EGALo made the title colors wrong. All 64 palette
   inputs are now checked against independently captured driver readback.

The profile's [recovery notes](../profiles/turbo-pascal/recovery-notes.md) and
[Pascal porting guide](../profiles/turbo-pascal/porting.md) turn these observations
into reusable procedures and non-proprietary fixtures.

## Port evidence and limits

The native port uses Free Pascal TP mode with SDL2/SDL_bgi. Tested targets include
Windows x64, Linux x64/ARM64 and macOS Intel/Apple Silicon, with bundled runtime
and relocation checks. Packed layouts, the 77-byte DOS save format, graphics,
input/audio and targeted gameplay scenarios are checked. Quest, death and ending
fixtures reach paths that ordinary smoke tests miss.

The browser port compiles shared Pascal gameplay to Wasm and uses a worker-based
BGI/WASI adapter, original-format persistent saves, audio and touch controls.
Chromium and iPhone-profile WebKit tests cover creation, movement, saving,
refresh/reload, import/export, real audio samples and touch-only play.

These ports remain previews: a complete story playthrough, broad browser/device
coverage and DOS-equivalent random streams are not established. Compiling to
Free Pascal or reaching an ending through a fixture is not proof of complete
behavioral equivalence. Original data/source integrity, fresh proprietary
compiler rebuilds and native/browser behavioral checks are separate claims.
