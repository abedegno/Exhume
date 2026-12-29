# Turbo Assembler 2.51: the assembler of Borland C++ 2.0

What rebuilding the assembler sources of Borland's tools added to [../borland-tc101/assembler.md](../borland-tc101/assembler.md), which
describes Turbo Assembler 2.0. TASM 2.51 has MD5 `cdc904c8c97f3650ace52db8a185edab`. "Control" marks a rule checked with a small test file.

## Encodings

- In the default mode, one pass, a forward `jmp near ptr` that turns out close is `EB xx 90`, and a forward `call far ptr` into the same segment is
  `0E E8 xx xx 90`. The backward call is `0E E8 xx xx`, without the `nop` (control).
- `/jNOSMART` keeps `81 /1` for `or reg,imm16`. It does not stop a jump from being shortened. For a near jump that must stay
  long, write `db 0E9h` and `dw target-($+2)`.
- Declare a far external outside the code segment. Inside it, TASM takes it for a neighbour and writes `push cs; call near`.

## Order of the public names

TASM writes public names in the order of its hash table. For a name, spelled as `/ml` keeps it:

    h = 0
    for each letter c:  h = (h rotated left by 5, 16 bits) xor c
    place = h and 8191

A name whose place is taken goes to the next one 11 places on. This decides the order of the entries in an overlay's stub ([linker.md](linker.md)).

## Order of the relocations

A forward reference in a table that also has `seg` relocations can change the order of the program's relocation table. This was seen in the
sources of TASM.EXE and TKERNEL.EXE. A table of three entries did not show it (control), so the exact condition is not known. If the relocations
come out in another order after you name something, look for a new forward reference first.

## Memory

TASM needs about 40 bytes for each public name, and the equates of a shared include file cost that in every module. When a large module stops with
"out of memory", keep equates that one module uses out of the shared file.

## Data that every module addresses

A shared file with `NAME equ 1234h` for each variable gives the right bytes, but breaks as soon as anything moves. Make the names public in the module that
has the data, and write `extrn NAME:abs` in each module that uses them, only for the names it uses.

A call from one module to another in the same segment can be hidden as a distance, `call near ptr $-9Bh`. The bytes are right, so no comparison finds
it. Write `extrn NAME:near` inside the segment. BC.EXE had eight of these, all in run-time library modules
([../../skills/modding-build/SKILL.md](../../skills/modding-build/SKILL.md)).
