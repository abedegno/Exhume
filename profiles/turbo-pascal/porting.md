# Porting recovered Turbo Pascal to Free Pascal and WebAssembly

Use the byte-matching DOS build as the preservation reference. Free Pascal is a
port compiler, not a replacement toolchain for proving the original DOS bytes.
This is a Pascal companion to Exhume's C-oriented port workflow; it does not add
a complete Pascal backend to the existing C runtime or replay tools.

## Establish data and arithmetic contracts first

Compile small fixtures in both Turbo Pascal and Free Pascal TP mode. Measure
`SizeOf` and field offsets, then compare output to explicit expected bytes,
rather than serializing and reading back with the same possibly wrong layout.

- `string[N]` occupies N+1 bytes, including its length byte, with no C terminator.
  Check short-string mode explicitly instead of accepting a managed string.
- Check Integer, Word, LongInt and ShortInt widths and signed comparisons. TP
  mode helps but does not guarantee identical arithmetic, random streams or ABI.
- Record alignment must match each disk format. Host pointer size and image
  buffer sizes need host-width types; those changes must not widen disk fields.
- Pascal's rightmost array index varies fastest. Apparent map transposition may
  be a storage-order difference rather than changed map data.
- Tagless variant records preserve overlapping views; do not add a selector tag.
- Treat overflow, out-of-range indexes and adjacent storage accesses as observed
  original behavior. Document intentional port fixes separately.

The synthetic [LAYOUT.PAS](examples/port-contracts/LAYOUT.PAS) writes a 25-byte
record, checks offsets and demonstrates these views. Run from a writable scratch
directory so generated records never enter the source tree:

```sh
mkdir -p build/pascal-contracts
fpc -Mtp -FEbuild/pascal-contracts -FUbuild/pascal-contracts \
  -obuild/pascal-contracts/layout profiles/turbo-pascal/examples/port-contracts/LAYOUT.PAS
(cd build/pascal-contracts && ./layout)
python3 profiles/turbo-pascal/tools/tplayout.py build/pascal-contracts/LAYOUT.DAT
```

For Turbo Pascal, copy the fixture to a writable DOS directory, compile it with
the privately supplied TPC, run it, and check `LAYOUT.DAT` with the same verifier.
The fixture contains no game or vendor data. Hosted CI runs it with Free Pascal;
the case study records the separately supplied Turbo Pascal validation.

## BGI semantics need a mode-specific oracle

SDL_bgi can reuse BGI drawing algorithms and bitmap fonts, but its default color
mapping is not proof of the original driver's output. Preserve logical palette
indices in backing pages, then translate through the current palette during
presentation. Replacing already-rendered RGB values loses color identity when
multiple entries fade to black and later separate again.

Vampyr uses EGALo: driver 3, mode 0, BIOS 0Eh, 640x200. Here bits 0..2 select B/G/R,
bit 4 adds shared intensity, bits 3 and 5 are ignored, and dark yellow is corrected
to brown. The initial palette is `0..7,16..23`. The 350-line EGA interpretation is
different: do not use a universal 64-color RGB decoder for both modes.

[PALPROBE.PAS](examples/port-contracts/PALPROBE.PAS) records all 64 SetPalette
inputs using original GRAPH/EGAVGA driver calls and BIOS attribute/DAC readback.
The included [oracle CSV](examples/port-contracts/ega200-palette.csv) was captured
in DOSBox-X's VGA-compatible configuration with Vampyr's pinned TP 5.5 toolchain.
It is emulator/driver evidence, not a physical-EGA-hardware measurement.

Mount a writable working directory as C: and the private compiler/driver directory
as T:, copy the probe to C:, and run `T:\TPC.EXE PALPROBE.PAS /UT:\`, followed by
`PALPROBE.EXE`. It writes `PALETTE.CSV`. Six-bit DAC values convert with
`component * 255 / 63`. Validate the fixture or a fresh capture:

```sh
python3 profiles/turbo-pascal/tools/tppalette.py \
  profiles/turbo-pascal/examples/port-contracts/ega200-palette.csv
```

Also test page isolation, XOR restoration and image capacity. Vampyr allocates
an image for 22 pixels and captures 23; its DOS driver's eight-pixel row alignment
makes this fit. A host RGBA buffer needs the equivalent aligned capacity. Do not
conclude the original allocation was wrong from a host buffer's byte count.
Mask native floating-point traps appropriately before entering C/Cocoa graphics
libraries; Free Pascal and C can otherwise disagree about the exception state.

## Validate gameplay beyond compilation

Keep original assets read-only and use a separate save directory. On case-sensitive
hosts, asset lookup must account for DOS filename casing. Test original-format
saves, truncated input rejection without overwrite, creation, exploration,
combat, quests, death/resurrection and ending paths. Fixture entry points can
exercise hard-to-reach paths, but are not a full story playthrough.

Vampyr reused unmodified SDL_bgi for native graphics, with Pascal/C compatibility
code for indexed pages, input and speaker audio. The browser port compiles the
same Pascal gameplay to Wasm/WASI. Asyncify suspends blocking reads/delays in a
worker, with an explicitly reserved stack region rather than arbitrary low Wasm
memory. A browser adapter supplies BGI operations, WASI files and persistent DOS
saves; ordinary static hosting is sufficient without shared-memory isolation.

Audio must be started/resumed by a user gesture. Where available, Safari's
playback audio session avoids silent-mode behavior. Test actual nonzero audio
samples and resume after suspension, rather than checking only that an
AudioContext exists. Touch tests must exercise creation/text entry, prompts,
one-step movement, repeat-key cancellation, save and reload. Keep these platform
contracts distinct from claims of DOS-equivalent full gameplay.

The working implementations remain in the [Vampyr repository](https://github.com/abedegno/vampyr/tree/v0.3.0/ports).
The fixtures here are reusable now. A shared Pascal runtime/backend should be
extracted only with explicit interfaces and another consumer's validation;
copying the whole game adapter into every project is not a portability API.
