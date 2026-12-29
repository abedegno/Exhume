# Turbo Link 4.0: the linker of Borland C++ 2.0

What differs from, or adds to, Turbo Link 3.01 ([../borland-tc101/linker.md](../borland-tc101/linker.md), which describes the
overlay manager and the tables). Learned by relinking Borland's own programs, above all BC.EXE and BCC.EXE (borland-reborn).
"Control" marks a rule checked with a small test file.

## A data overlay must be one object

An overlay whose class is `@OVYDATA` holds only data. Give it one object file. TLINK makes a stub for the first object only. With a
second object in the overlay:

- its relocations go into the EXE header, where TLINK has not counted them;
- the table then lies over the beginning of the program;
- **TLINK gives no message**.

With a second object in nearly all of BC.EXE's data overlays, the header had 4,799 relocations and room for 2,032. The surplus covered 618
bytes of the start-up code. (Seen in the linked file; that program was not run.) Overlays of code may have any number of objects.

Check a linked program with the words at 06h (number of relocations) and 08h (paragraphs in the header). The table starts at the word at
18h, and `start + 4 * number` must not pass `16 * paragraphs`.

## Which functions were one source file

- **Calls inside one overlay.** The compiler writes `0E E8` (`push cs; call near`) itself only for a function that is defined earlier in the same file (control).
  A call to a later function of the file, or to another file, is a far call, which TLINK turns into `90 0E E8`. So a backward call `0E E8` without the
  `nop` means one file, unless the file went through TASM. `90 0E E8` proves nothing for a forward call. For a backward call it means two files.
- **Order of the stub entries.** TLINK numbers the entries of each module from its last public name to its first, and the compiler
  lists publics by a key of the name ([../borland-tc101/bssorder.py](../borland-tc101/bssorder.py)). One rising sequence of keys is one module. If it starts again
  in the middle of a stub, there are two.
- **For an assembler module** the order comes from TASM's hash table instead ([assembler.md](assembler.md)).
- With names you invented, the order proves only that the names are consistent. It supports a split that other evidence already suggests.

## Relocations show what made an object

The compiler writes fixups from the end of a record to its beginning, and TASM from the beginning to the end. In a program where TLINK keeps that
order, the relocations of a segment show whether the file went through TASM (`-B`). This found five such files in TDW.EXE.

## Capital letters in the overlay manager's data

The overlay manager's data holds the name of the program and its drive. TLINK.EXE writes them in small letters. The linker inside the IDE wrote capitals
in the one test that was made. BC.EXE has capitals, so Borland probably linked it in an IDE. The rest of the file does not depend on it.

## Windows programs

TLINK `/Tw` packs code segments into segments of up to 8,192 bytes. A segment that belongs to a group never joins the one before it, so a small
segment in the original can mean that its source had a group of its own (inferred from TDW.EXE).
