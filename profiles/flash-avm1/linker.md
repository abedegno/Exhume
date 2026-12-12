# Passive visuals, fresh actions, editable linkage

The source compiler's output and the shipped movie may assign different character
IDs or order visual tags differently. The linker preserves supported original
visual/font records and typed container/placement data, then copies complete fresh
publisher action sections unchanged into their declared associations. It never
rewrites AVM1 opcodes, branch offsets, action constants or event instruction bytes.

Supported executable containers are DoAction12, DoInitAction59, DefineSprite39,
DefineButton2(34) action tails and PlaceObject2(26) ClipActions tails. Primitive
asset tags are2,6,8,10,11,13,20,21,22,32,33,35,36,48,62,73,75,83,88. Font-name
metadata88 was present in a measured version8 target; this is a measured acceptance,
not a claim that every later tag is valid in every SWF8 player. Passive controls are
End/ShowFrame, background, protection, removal, frame labels, export tables,
non-AS3 file attributes, scaling grids and supported non-action placements.
Newer placement/button forms, imports, ABC and opaque DefineBinaryData are rejected.
The primitive envelope is validated; shapes, JPEGs and font programs are not rendered
or fully format-verified. AVM1 instructions are copied, not interpreted or verified.

Extraction stores code-free asset objects by SHA-256 and a typed layout. A code slot
contains only its kind and semantic binding. There is no fallback original action
payload in the asset catalogue or layout. Unknown mixed tags fail, including inside
sprites; an asset's tag cannot become an action or binary-data record by relabeling.

Bindings:

- Initializers use exported linkage names, with explicit order for anonymous ones.
- Timeline actions use the owning exported sprite/name, frame and action ordinal.
- Clip actions additionally use placement depth and ordinal; buttons use linkage name.
- Anonymous code-bearing sprites/buttons use explicit authoring order. Adding/removing
  them requires updating the source linkage layout. All expected and supplied bindings
  must match exactly, and ambiguous export names/IDs are rejected.

**Never resolve editable code by its old hash.** Identical bytes can occur at several
placements. Deduplicating them loses independent source edits: an unchanged copy may
be silently selected after another copy changes. The extracted bindings keep those
origins distinct. Synthetic tests change only one equal action, change class IDs,
and grow code past a short tag's63-byte limit. Only tag/container lengths change;
every selected action section must remain exactly its publisher's bytes.

The exact gate compares the complete encoded file literally, including compression,
metadata and envelopes. Extraction measures the CWS zlib level when reproducible
with levels0–9; otherwise it fails explicitly. No normalization yields exact success.
The editable path uses the same bindings with current source, without a final
original-file hash gate. It makes no runtime-equivalence or complete-coverage claim.
