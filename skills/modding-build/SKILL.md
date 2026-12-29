---
name: modding-build
description: Use when the sources of a byte-matched, exactly linked DOS decompilation are to be changed by any size (a fix, a mod, the first step of a port) and still linked into a running executable; and to audit the layout for addresses written as numbers, which matching and the exact link cannot see. Also for an armcc5 Cortex-M firmware: new code in free flash, and proof that the original's bytes changed only where the mod says.
---

# Modding build

Paths are relative to the Exhume checkout. The exact link proves the sources; the modding build lets them change. It needs an exact link that works first (skills/link-and-diff). docs/link.md, "The modding build" and "Layout audits", has the reasons behind each step.

## Steps

1. Exact link once, with every source matching and verifying: `python3 examples/uw2/link.py` (or the project's own link). It leaves a snapshot in `<build>/LINK/base`: each matched object, its source's SHA-1 and where its data sits. If any object fails to verify, no snapshot is written; fix that first.
2. Check the modding build against it with nothing changed: `python3 examples/uw2/link.py --mod`, then `cmp <build>/MODLINK/out/GAME.EXE <build>/LINK/out/GAME.EXE`. They must be identical. A difference means the snapshot or the `dw offset` names in extracted data are wrong.
3. Audit the layout before trusting a changed build (below).
4. Edit and link: `python3 examples/uw2/link.py --mod`. Only sources whose text differs from the snapshot's are compiled, into `<build>/MODLINK/src`; the matched objects stay as they were, so reverting a source brings back the exact link. To build from a copy of the sources instead, point `[project] src` at it (UW2's config reads `EXHUME_SRC`).
5. Boot and look: `node tools/rungame.mjs --data GAMEDIR --as GAME.EXE <build>/MODLINK/out/GAME.EXE shot- ... s:NAME ... m:MARKER`. Read every screenshot. Go as far as the program's main scene (UW2: through character creation into the 3D view), not just the title: layout faults show where data is used, not where it is loaded. `m:TEXT` searches the guest's memory; make new code change a marker string at run time and search for the changed text, so the run proves the new code ran. rungame exits 1 when a search finds nothing.

## Layout audit

A literal address and a symbolic one assemble to the same bytes, so a number that should have been a name matches and links exactly, then breaks when anything before it moves.

1. `python3 tools/addrscan.py` lists every operand with no fixup that could be an address; `*` marks those that may go through DGROUP or an unknown segment. Set `[layout]` in exhume.toml first (far data entries, library objects, dispatchers; docs/config.md). `--entries` and `--jumps` show the segment register states it inferred, which is how to check a surprising line.
2. Read each `*` line against the source and the IDA listing. Write real addresses as names (`offset DGROUP:_name`, the variable in C), then match, verify and exact-link again: the bytes must not change. Note every line that is not an address and why (a coordinate, a divisor, a BIOS address, a table IDA decoded as code).
3. Boot with DGROUP shifted: add a new initialised array early in DGROUP's data and boot to the main scene. Compare with the exact build's screenshot at the same point (`python3 tools/pngdiff.py A.png B.png X0 Y0 X1 Y1`, over a rectangle that does not animate).
4. If it differs, bisect: add a `_BSS` array to one file at a time, in link order, link `--mod`, boot, compare. Padding before the variable breaks the scene and padding after it does not, so the boundary is the file holding the variable. Then find who uses its address as a number, and widen the scan if it missed it.
5. List what still has to keep its length: extracted data with internal offsets, assembly modules that address their own far data by number (`addrscan.py --all`). Those change only at the same length until they have names.

## Pad everything, then run it

The audit finds numbers that look like addresses. It misses a distance, such as `call near ptr $-9Bh` from one assembler module to another. The bytes are right in
every comparison, because nothing has moved. BC.EXE, the IDE of Borland C++ 2.0, passed all its byte checks with eight of them.

1. Link a copy with padding between everything: a few bytes in front of each object, and between the functions and variables of the C sources. Vary the sizes, odd ones too, and make
   the choice repeatable from a seed.
2. Check that each padded object is the plain one plus padding, and that each address still stands for the same thing.
3. Run it and the original through the same session, and compare the screens and the files they write. A check of bytes alone is not enough.
4. Run the original twice as well. What differs between those two runs (clocks, free memory, bytes left on the stack) is not the padding's fault.
5. Repeat with a second seed.

## Rules

- Edit a copy or a branch, never the matched tree, unless the change keeps the bytes and passes match, verify and the exact link.
- A new source file needs a place in the link order (the link's module lists) before `--mod` will take it.
- Keep DGROUP's static data, stack and near heap under 64 KB (profiles/borland-tc101/linker.md).
- Report a modding build as proven only after it reaches the main scene and the marker search succeeds; a title screen is not enough.

## A linked image (armcc5): new code in free flash

A Cortex-M firmware has no relocations and its code calls by PC-relative offsets, so the safe
mod leaves every original function where it is and puts new code beside the image. The modded
build, `python3 tools/gate.py game` (profiles/armcc5/tools/armmod.py), does that and proves it:
the gate (skills/link-and-diff) rebuilds the edited tree, and every byte that differs from the
original must be one the mod declared. It needs a gate that passes first.

1. Write the new code in its own directory outside `src` (or list the directory in
   `[gate] exclude`), so the exact build never sees it. It may call any original function and use
   any original global by its map name: every other symbol is linked at its map address.
2. Set `[mod]` in exhume.toml (docs/config.md): `sources`; `code`, free flash after the image;
   `ram`, above everything the image uses, its data and the stack (the build checks both).
3. Run it with no edits first. The image must come back identical, with the new piece after it.
4. Make the original reach the new code with the smallest edit that does it, as `[[mod.replace]]`
   rules (each string must occur exactly `count` times) or patches: a vector pointed at a new
   handler, an entry of a function table pointed at new code, a table's uses pointed at a larger
   copy in the new RAM, a range check widened. Keep every original function the same size; new
   behaviour goes in the new piece.
5. Declare each difference those edits make as a `[[mod.allow]]` rule with its count: `word` (a
   vector or pointer now holding the new symbol's address), `pool` (literal pool words moved to
   the same offset in a new table), `imm` (a Thumb immediate, `cmp r1, #7` to `#8`), `range`
   (data the mod rebuilds, which may compress to another length). Then build: any other byte
   that differs, or a rule that meets a different count, fails the build. That check is what
   shows the original code is otherwise untouched.
6. The output is `<build>/mod/NAME-mod.hex` (or `.bin`) in the original's format, and the new
   symbols beside it. Nothing here flashes it.

Rules:

- The new RAM is not in the original's region table, so nothing zeroes or loads it at reset.
  Set the mod's state up on first use, or in a reset hook the vector points at before it jumps
  to the original reset handler; test it with random power-on RAM. armcc keeps zero globals of up
  to 8 bytes in `.data` (`--bss_threshold`), so "zero-init" is no exception.
- A handler called through an original table gets what the original's callers give it and
  nothing more: an entry the original only called at start-up for some slots may never be called
  for the new one. Read the callers before relying on an init hook.
- Edit the copy (`<build>/mod/tree`), never the matched tree; its gate must still pass unchanged.
- Report a mod as working only after it has run (in an emulator or on the device) with the
  check passing; a build that links is not proof it behaves.

## Flash8/AVM1 profile

For `flash-avm1`, use [the profile](../../profiles/flash-avm1/README.md) and
[its measured linking rules](../../profiles/flash-avm1/linker.md), not the DOS/OMF
routines. Shared build/match/verify/merge/gate commands operate on the whole movie.
Accept Flash receipts only when their attempt ID matches a successful current
`attempt.json`; failed preflight can preserve old artifacts as protected inputs.
Only exact mode compares complete file bytes; editable publication permits changed
source sizes. Keep passive drawings/fonts separate from application actions, and
bind duplicate actions by symbol/timeline rather than an old digest. Check a real
source edit in the delivered artifact. Fresh action provenance and exact bytes do
not establish complete source coverage or runtime behavior. Proprietary tools,
SDKs, target data and installed prefixes remain project-supplied. Flex/AS3 is outside
this profile. Preserve normal compiler activation; do not automate installation or
activation work as part of recovery.

## Classic JVM profile

Use [the JVM profile](../../profiles/jvm-classic/README.md) for `jvm-classic`.
Pin the historical compiler and platform separately from its launcher/analysis host.
Compile the seed and try bounded mechanical line recovery before agent repairs.
Combine anchors from every class emitted by a SourceFile, including nested classes.
Only raw classes plus the complete encoded JAR can establish exact acceptance;
normalized instructions/CP order are diagnostic. Use `jvm_project.receipt_current`
to check matching successful journals and failed-preflight invalidation markers. Editable builds consume current source without old source-hash edits.
Supplied classpath/resource ownership, complete source coverage and runtime behavior
remain independent claims. Use [schema2 Jar Jar/JiBX steps](../../profiles/jvm-classic/historical-steps.md)
with pinned unchanged tools, retained before/after evidence and exact generated/modified
ownership. Never replace them with application byte edits or a reference-class fallback.

Use [JVM deployment graphs](../../profiles/jvm-classic/deployment-graphs.md) for
fresh source dependency order and nested JAR/WAR/EAR packaging. Each class/archive
member needs an explicit producer; extraction emits unresolved source ownership,
never compiled resource fallbacks. Keep supplied vendor/compile-only artifacts,
generated classes and source-built modules distinct. Check encoded bytes at every
packaged level; unpacked intermediate JARs earn no invented whole-file reference
identity. Graph journals, fresh dependency attempts and unproven runtime/source
coverage follow the same consistency limits as individual modules.
