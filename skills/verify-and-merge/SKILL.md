---
name: verify-and-merge
description: Use when a source file reports WHOLE SEGMENT MATCHES and is to be accepted into a byte-matching decompilation - check everything match.py masks (fixups, data, BSS, far data, names) and merge the file through the gates that keep symbols.tsv and matched.txt consistent. Also use after any rename.
---

# Verify and merge

Paths are relative to the Exhume checkout. Only one merge at a time: symbols.tsv and matched.txt are shared.

## Provider identity and proof scope

Before reconstructing a linked library, use [recover-linked-library](../recover-linked-library/SKILL.md): search historical GitHub releases, source/SDK archives and sibling versions first. A masked match is a placement candidate. Bind each import to an actual provider: pinned library/member identity or independently proved owned contribution, PUBLIC/EXTDEF scope, selected instance, typed relocation field, addend, segment/group frame and final address. Two private symbols with the same spelling are not one global provider. Preserve native first-wins and duplicate-definition selection; document exact allowed duplicates rather than suppressing warnings globally.

Report which providers are independently witnessed and which are merely nominated from original member calls. Replaying a consumer with names inferred from that same consumer is circular evidence. Prove code, initialized data, BSS ownership, alignment and every relocation together; publish byte totals separately from recovered historical-source credit.

Compare semantic objects across timestamped compiler runs as described below, while freezing the actual RAW output/hash before parsing and staging in each run. Semantic equality is not serialized object identity. Then use [link-and-diff](../link-and-diff/SKILL.md)'s staged gates: contribution, loaded image, serialized native image and complete bound file. A current full-file equality does not erase retained earlier negative evidence.

## Verify

`python3 tools/verify.py src/FILE.C` reads the last build and checks what match.py masked:

- every extern resolves to one address everywhere it is used, and no two externs share one (two names for one function);
- the file's own publics land where the EXE has them, including overlay stub entries (a public with no stub entry was static in the original);
- references into the file's own code land where the object says (calls to later functions, jump tables, function addresses stored as data);
- `_DATA` equals the EXE's bytes at one agreed base; pointer tables inside it are checked and masked; `_BSS` references agree on one base;
- the file's own far data segments are placed, sized against the overlay segment table and compared;
- every name agrees with symbols.tsv (one name per address, one address per name).

It ends `-- fixups and data verified` or lists each PROBLEM. Fix the source, never the tool or symbols.tsv, to make a problem go away; if verify is wrong, say so with evidence.

## Merge

`python3 tools/merge.py src/FILE.C` is the only way a file becomes matched. It builds fresh, requires WHOLE SEGMENT MATCHES, requires a clean verify, runs `verify.py --update` (which refuses to write symbols.tsv on any problem), adds the target to matched.txt and refreshes the map's files.tsv. It stops at the first failure and changes nothing.

Then commit the source, symbols.tsv and matched.txt together, with the file's evidence in the message (switches, names recovered, what verify found).

## Renames

After renaming anything that other files use, rebuild every object (`python3 tools/build.py --all`), check every file still matches and verifies, and rebuild symbols.tsv from scratch: `python3 tools/rebuild-symbols.py`. Never patch symbols.tsv by hand. Patching leaves stale names behind: Exhume's rebuild of UW2's symbols.tsv dropped two names for variables OVR166.C had since made static.

## The build must be the one you test

Stop when the build fails. A script that goes on tests the binary of the last good build, and that passes. In one project a rename broke the build of a port, and
its comparison with recorded results still reported success. Delete the old output first, or make the test depend on the build's exit status. When you
write a new check, prove once that it fails: on a wrong byte, on a crash and on a missing input.

## Failure modes this catches (all from UW2)

- A wrong callee behind a MATCH: OVR112 called `strncmp` where UW2 calls `strnicmp`; a Codex draft of ovr103 had about 20 wrong extern names.
- A constant where the original had a relocation (SEG032's `0x5DFD` was a segment). verify sees fixups the object has; the link sees relocations the object lacks.
- One name for two variables (OVR108's `sound_fpage` and the DS:34AA one; `hitz` in SEG007 and SEG024).
- A file's data starting at an odd address: it is missing the byte before (five files).
- Stale objects: a failed compile used to leave the previous object in place. build.py deletes the object before building, and merge.py always builds fresh.
- Objects from different DOS emulators (emu2, DOSBox-X, js-dos) never compare equal byte for byte: Turbo C records each source's and header's time stamp in dependency comments, and each run stages its own copies. Compare objects by segments, data, publics, externs and fixups (what match and verify read, and what prove.sh compares), never by file hash. On UW2 every object agreed across all three that way, and the links were byte-identical.
- An empty object counted as built: a js-dos session that died part way through a batch left a zero-length object with no log. build.py now requires each source's own log and a non-empty object, and dosrun.mjs never copies back a damaged output.
- A gate that hid its own failure: piping `verify.py --update` through `tail` lost its exit status, and two files merged with seven symbol conflicts. merge.py checks every exit status.
- `verify.py FILE --update`: the flag goes after the file.
