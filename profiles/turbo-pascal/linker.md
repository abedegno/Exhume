# Turbo Pascal Built-in Linker, MZ & FBOV Overlay Layout

Turbo Pascal (`TPC.EXE` / `BPC.EXE`) does **not** use `TLINK` for Pascal units. It compiles each
`.PAS` unit to a proprietary `.TPU` file and links the final `.EXE` (and optional `.OVR`) with its
own built-in smart linker.

## Smart linking

- At link time, `TPC` traces reachable symbols starting from the main program's `begin ... end.`
  block and unit initialization blocks, dropping any unreferenced procedure, function, or data
  declaration from `.TPU` and `TURBO.TPL`.
- That is why `tpmatch.py` generates a small driver (`MATCHDRV.PAS`) that takes `@Unit.Proc` of
  every routine in the unit under test: without a reference, `TPC` would strip routines not yet
  called by the rest of the project.

## Executable structure

1. **No `TLINK` `0xFB` header marker:** Unlike Borland C executables, `TPC`-linked `.EXE` headers
   do not carry `FB <ver>` at offset `0x1E`.
2. **Entry point unit initialization chain:** At `CS:IP`, `TPC` emits a sequence of `call far`
   (`9A off16 seg16`) instructions—one per linked unit that has initialization code, starting with
   `System`, followed by RTL/user units in `uses` order, then the main program body.
   `tpimage.py inspect` and `tpmap.py init` walk this chain to discover resident unit segments
   automatically.
3. **One code segment per unit:** Each resident unit occupies its own paragraph-aligned `CODE`
   segment (zero-padded to a 16-byte paragraph boundary).
4. **Single `DATA` (`DGROUP`) + `STACK`:** All units share one `DATA` segment (`DGROUP`). In a
   full rebuild, every unit's globals must land at their original DGROUP offsets (commonly achieved
   by declaring unattributed globals in offset order in a shared `globals_unit` until moved to
   their owning units).
5. **External assembly (`{$L FILE.OBJ}`):** Hand-written assembly routines are assembled with
   `TASM /ml` into OMF `.OBJ` files and linked into the enclosing Pascal unit's code segment via
   `{$L FILE.OBJ}` + `external;` declarations.

## Borland Turbo Pascal `FBOV` overlays

When a program uses the `Overlay` unit (`{$O+}` / `{$O UnitName}`), `TPC` emits an `FBOV` overlay
stream—either as a separate `GAME.OVR` file or appended directly after the MZ load module:

```
FBOV stream:
  +00  "FBOV"          4-byte magic
  +04  uint32          payload length (file_size - 8)
  +08  overlay[0]:     code_size bytes of machine code + fixup_size bytes of uint16 fixup offsets
  ...  overlay[N-1]:   code + fixup offsets
```

In the resident MZ load module, each overlaid unit has a paragraph-aligned **overlay stub segment**:

```
Stub segment (paragraph-aligned in resident EXE):
  +00  CD 3F           INT 3Fh (overlay loader trap)
  +02  uint16          saved return (0 on disk)
  +04  uint32          file_offset inside FBOV stream
  +08  uint16          code_size (bytes)
  +0A  uint16          fixup_size (bytes of uint16 segment-fixup offsets following code)
  +0C  uint16          entry_count (number of exported entry thunks)
  +0E  uint16          link / stub chain word
  +10..+1F             runtime loader fields (zero on disk)
  +20  entry[i]:       CD 3F <uint16 code_offset> 00  (5 bytes each, i = 0..entry_count-1)
```

Calls from other units target `stub_segment : (0x20 + 5 * i)`. `tpimage.py overlays` validates
that all stub segments tile the `FBOV` stream with zero gaps and extracts every exported entry
offset automatically.

## Detailed `.MAP` format (`TPC /GS /GP` or `/GD`)

`TPC` writes a Borland-format `.MAP` file with:
- `Start  Stop   Length Name                   Class` (one `CODE` row per unit, one `DATA` row, one `STACK` row)
- `Publics by Value` (`SEG:OFF  UNIT.SYMBOL` or `SEG:OFF  SYMBOL` for every interface procedure, function, and global variable)
- `Line numbers for UNIT(FILE.PAS) segment UNIT` (when `/GD` is given)
- `Program entry point at SEG:OFF`

Because `.MAP` lists only `interface` symbols, every top-level routine being matched must be
declared in the unit's `interface` section.
