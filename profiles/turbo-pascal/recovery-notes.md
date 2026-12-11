# Recovery lessons from Vampyr

These additions extend the existing `turbo-pascal` profile. They do not define a
new compiler family or change the matcher's operand-classification rules.
See the [Vampyr case study](../../docs/case-study-vampyr.md) for evidence and limits.

## Identify the compiler without overclaiming

A small probe links only the runtime routines it uses. A larger game's SYSTEM
or GRAPH unit can contain additional routines and different internal placements.
An offset-by-offset unit comparison can therefore differ even with the correct
compiler. Conversely, Vampyr's CRT probe matched both TP 5.0 and TP 5.5. One shared
runtime unit does not uniquely identify a compiler release.

```sh
python3 profiles/turbo-pascal/tools/tptc.py probe \
  --candidates /private/tp50 /private/tp55 /private/tp60 \
  --units SYSTEM CRT GRAPH --source /private/probes/GRAPHCHK.PAS \
  --json build/compiler-probes.json --config exhume.toml
```

The optional source should exercise the library operations actually present in
the target. Related `.PAS`, `.INC`, `.OBJ` and `.TPU` files in its directory are
staged with it. Without `--source`, the existing small SYSTEM-oriented probe is
used; merely listing GRAPH in `uses` does not retain every GRAPH routine.

The report records target/support-file SHA-256 values, each requested unit's
comparison, errors, ranking and explicit `ambiguous`, `inconclusive`, `incomplete`
or `unique_rtl_match` status. Missing units and failed candidates make the set
incomplete. Legacy `--unit SYSTEM` remains supported.

Rankings include disjoint 32-byte target windows found exactly in only one of the
supplied candidates. These are raw-byte hints, not relocation-aware proofs;
identical library fragments and an incomplete candidate collection limit their
meaning. Overlapping windows do not count as independent observations. Window
counts never turn a failed comparison into a passing one or break an acceptance
tie. Exit zero requires exactly one candidate matching every requested unit,
with no candidate errors. Even that is only an RTL result: finish with the full
routine/mutation gate and exact executable comparison.

## Pin all compiler and support inputs

Do not assume every Borland unit is inside `TURBO.TPL`. The TP 5.5 installation
used for Vampyr supplies `GRAPH.TPU` separately. A statically linked BGI driver
is another build input, not application code that needs reconstructing.

```sh
python3 profiles/turbo-pascal/tools/tplock.py capture \
  --home /private/tp55 --lock toolchain.lock.json \
  --files TPC.EXE TURBO.TPL GRAPH.TPU EGAVGA.BGI
python3 profiles/turbo-pascal/tools/tplock.py verify \
  --home /private/tp55 --lock toolchain.lock.json
```

Only filenames and hashes enter the lock. Capture records the supplied files;
it does not establish their provenance or matching compiler version. Locks are
not overwritten automatically. After reviewing the lock, add to `[pascal]`:

```toml
toolchain_lock = "toolchain.lock.json"
```

Normal compiler invocations and the gate validate it; the gate checks before
using cached results and incorporates the lock content into its cache key.
Explicit candidate homes used by `probe` bypass the project's selected lock so
other versions can be inspected. Keep the lock comprehensive: only listed files
are covered. Include any external units, drivers and assembler actually used.

## Recreate linked binary objects locally

A `{$L}` object can wrap an unchanged driver or data block. Generate that wrapper
from the privately supplied original bytes rather than distributing the driver,
generated object or a proprietary BINOBJ executable:

```sh
python3 profiles/turbo-pascal/tools/tpbinobj.py \
  /private/tp55/EGAVGA.BGI src/EGAVGA.OBJ --symbol EGAVGADriver
```

Place the generated object beside the unit containing `{$L EGAVGA.OBJ}` so both
unit matching and the full rebuild stage it. Keep `.OBJ` ignored by Git. The tool
prints its SHA-256; `--sha256 EXPECTED` rejects an unexpected object before writing.
The BINOBJ-compatible form is a single 16-bit CODE segment, public symbol at
zero, 1024-byte LEDATA chunks and checked OMF record sums. Inputs larger than
65,535 bytes and other BINOBJ variants are deliberately unsupported. This exact
form reproduced Vampyr's locked object and complete executable; that does not
claim compatibility with every historical BINOBJ version.

## Readable records can preserve the original bytes

Use named fields when their offsets and access widths are established. Where the
binary genuinely uses overlapping views, a tagless variant record can express
those views without introducing storage for a discriminator:

```pascal
type
  THealth = record
    case Byte of
    0: (Value: Integer);
    1: (Low, High: Byte)
  end;
  TInventory = record
    case Byte of
    0: (Counter: Byte; Items: array[1..5] of Byte);
    1: (Raw: array[0..5] of Byte)
  end;
```

A named selector (`case Kind: Byte of`) allocates a tag and changes the layout;
`case Byte of` does not. Preserve record/array bounds, integer signedness, access
width, variable declaration order and the expression shape that computes an
address. Equivalent Pascal expressions need not produce identical instructions.
A negative or excessive array index may deliberately access the next field;
first prove that relationship from instructions and storage, then describe it
with an overlapping view where the gate permits. Do not silently fix it in the
preservation build. Do not apply `packed` everywhere without measuring: preserve
the target compiler's actual alignment and directives.

Make one structural change at a time, run the unit gate, then compare the complete
executable after each accepted batch. Keep original, inferred and descriptive
names distinct in evidence. Related releases can support a name without proving
that it was the DOS source's spelling. No source-text or comment recovery claim
follows from machine-code identity.

The [layout fixture](examples/port-contracts/LAYOUT.PAS) demonstrates short-string
storage, a tagless overlapping view, field offsets, array ordering and a fixed
file record. It is a contract example, not an automatic source rewriter.
