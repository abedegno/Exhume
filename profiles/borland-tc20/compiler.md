# Turbo C 2.0, MASM 3.00 and TLINK 2.0: what is established

Learned on Ultima VI (u6-decompiled, branch `portable`), whose GAME.EXE, U.EXE and END.EXE that
project rebuilds byte-identical with these tools in DOSBox. Only what was observed is written
here; matching rules for the compiler's code generation are in that project's
docs/LESSONS_DECOMPILATION.md and are not repeated or re-proven.

## The tools

| Tool | Banner (its own output) | Size, MD5 |
| --- | --- | --- |
| TCC.EXE | `Turbo C  Version 2.0  Copyright (c) 1987, 1988 Borland International` | 179917, 349a29876be3d5de34adbd9e0238f8cd |
| TLINK.EXE | `Turbo Link  Version 2.0  Copyright (c) 1987, 1988 Borland International` | 21717, cf212532158da04652fcc3af8b65dcdc |
| TLIB.EXE | `TLIB  Version 2.0   Copyright (c) 1987, 1988 Borland International` (string) | 31104, d513a742912d8381c9b866a765b47986 |
| MASM.EXE | `Microsoft MACRO Assembler  Version 3.00` | 77362, 21 Nov 1984, 3ba4307324e6595fe2dcf621b21f0b15 |

MASM.EXE is taken from the IBM/Microsoft floppy image in u6-decompiled's `tools/masm300`
(`mcopy -i IMAGE ::MASM.EXE`). The Turbo C directory's `TURBOC.CFG` holds `-IC:\TC\INCLUDE` and
`-LC:\TC\LIB`, which name no directory in a staged C:\; the profile's command line names
`C:\INCLUDE`, where the staged directory's headers are. TLINK 2.0's usage text lists no overlay
option, so nothing in this toolchain rewrites far calls (`overlay_call_rewrite = false`).

## In the executables

C0M.OBJ's `_DATA` holds, from offset 4, `Turbo-C - Copyright (c) 1988 Borland Intl.`, then
`Null pointer assignment`, `Divide error`, `Abnormal program termination`. All three Ultima VI
programs contain them, and all three have Borland's linker marker FB 20 at 1Eh
(tools/fingerprint.py: "Turbo C 2.x's TLINK"). GAME.EXE is packed with Microsoft EXEPACK
(`Packed file is corrupt` near its end); the strings are still readable in the packed file, but
their file offsets are not load-image offsets, so the DGROUP suggestion is only valid on an
unpacked copy (u6-decompiled's tools/exepack.py unpacks it; Exhume has no EXEPACK unpacker).

## Switches the game used

- GAME.EXE, SRC/MAKEFILE: `tcc -I$(INCLUDE) -d -mm -p -c -Z -O` (`.c.obj`), and `-mh` in place of
  `-mm` for padding.c, monsdata.c and msgs.c. A project sets the first in `[toolchain] c_opts`;
  the three huge-model files need an `/* opts: */` line.
- U.EXE and END.EXE, tools/u/ubuild.py: `-mm -c -O -G` (the profile's default, without the `-c`
  the command line adds); the OSI library's C `-mm -c -G` (no `-O`).
- Assembly: `MASM /Mx FILE;`. The MAKEFILE and SRC/OSILIB/doit.bat name TASM for OSI_FILE, MOUSE
  and BSS, but the project assembles them with MASM 3.00 too, with the instructions TASM encodes
  differently written as `db` (LESSONS_DECOMPILATION.md, section 4).
- C with inline assembly was built as `tcc -S` and then `MASM /Mx` (ubuild.py). TCC.EXE's own
  `-B` runs `tasm.exe` (a string in TCC.EXE; `-Exxx` names another assembler); not tried here.

## The objects

- THEADR is the source's name in lower case, however the command line spelled it
  (`gamestat.c` for `GAMESTAT.C`). A COMENT of class 00 holds `TC86 Borland Turbo C 2.0 `.
- Dependency records: one COMENT of class E9 per file read (DOS time and date, then the name as
  opened: a quoted include by its bare name, a system header by the `-I` directory plus its name,
  `\TOOLS\TURBOC20\INCLUDE\dos.h` in the original builds), ended by an empty E9. So an object
  depends on the source's and every header's modification time and on the `-I` spelling, though
  the linked program does not. tools/dosrun.mjs keeps staged files' modification times, and a
  project whose original build spelled the include directory differently sets
  `[toolchain] c_command`.
- The medium model's code segment is `FILE_TEXT`, class `CODE`; `_DATA` (DATA) and `_BSS` (BSS)
  in DGROUP. In the huge model the data segment is `FILE_DATA`, class `DATA` (MSGS.OBJ).
- Public names: `_name` (cdecl, U.EXE); with `-p` upper case and no underscore (GAME.EXE's
  GAMESTAT.OBJ: `AVATARPORTRAIT`). With the default `-i`, names are cut to 32 characters after
  the underscore (a probe: `_far_function_name_that_is_very_l`).
- MASM 3.00 writes `A` as every module's THEADR (RAND, DELAY, INFLATE, SOUND1, BSS), and records
  whose checksums satisfy tools/dosrun.mjs's OMF check.

## Line ends

Turbo C 2.0 misreads a file whose lines end in a bare LF: SRC_U/u.h, checked out with LF ends,
gave `Error u.h 1: Unexpected end of file in conditional started on line 0`. ubuild.py rewrites
every source and header with CRLF ends before compiling; the profile's `[stage] crlf` has
tools/build.py do the same with the files it stages (the copy keeps the file's time).

## Messages (the profile's [log] patterns)

- TCC: `Error FILE LINE: ...`, `Warning FILE LINE: ...`, then `*** N errors in Compile ***`.
- MASM 3.00 prints its listing's offending lines with ` E r r o r   ---<tab>N:message` under
  each, then `Warning Severe`, `Errors<tab>Errors` and the two counts (`0<tab>3`). The counts
  decide: severe errors fail the build, warnings are reported.

## Proven equal

Through Exhume's build path (tools/build.py, dosrun.mjs, dosbackend.mjs), in emu2 and in
DOSBox-X, gamestat.c, egg.c and objcmd.c (GAME.EXE's switches) and OSILIB's RAND, DELAY, INFLATE
and SOUND1 (MASM) gave objects byte-identical to the ones u6-decompiled's tools/dosbuild.py
builds, with `c_command` naming `\TOOLS\TURBOC20\INCLUDE` as that build does. SRC_U's
credits.c and transfer.c (U.EXE's switches) were identical but for the dependency records'
times, which in ubuild.py's objects are the moment it rewrote the files; given that time, they
were byte-identical too. With the profile's own `-IC:\INCLUDE`, every record but the
dependency records is identical.
