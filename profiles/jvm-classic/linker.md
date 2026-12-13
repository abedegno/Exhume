# Classic JAR identity and fresh packaging

JAR identity is two problems: each class payload, then the ZIP container around
classes/resources. Matching disassembly is weaker than matching class bytes;
matching decompressed members is weaker than matching complete JAR bytes.

The owned classic ZIP writer preserves member metadata, local versus central entry
order, timestamps, comments, extras, flags, stored/deflated methods and signed data
descriptors. It compresses fresh payloads; original compressed application bytes are
never an output fallback. Extraction searches a bounded set of zlib levels and
requires literal full round-trip equality. If compressor versions, local/central
metadata or unsupported envelope features differ, extraction refuses the recipe.
That refusal is not evidence the Java source is wrong.

The scope excludes ZIP64, encrypted/split/signed JARs, nested JAR/WAR/EAR members,
prefix/suffix data, special filesystem entries and unsupported flags/methods.
Archive comments containing the ZIP end-record signature are currently unqualified
and rejected; ordinary comments without that signature are preserved. Encoded
and total declared expanded sizes are limited to64MiB. The bounded classic reader is
not a general hostile-archive sandbox or a verifier for opaque resource contents.

Compilation and packaging consume only staged source, fresh compiler classes and
declared resources/layout. Reference class payloads are used only by one-time
extraction and the separate identity comparison. Missing/extra class inventories,
including nested classes, fail before publication. Current source changes do not
need original source-hash updates. Jar Jar/JiBX are [explicit pinned historical steps](historical-steps.md) with preserved
before/after ownership, not generic payload edits.

Normalized CP-order/nest/metadata comparisons may help explain a difference, but
cannot earn raw acceptance. Source-built dependency coverage and runtime behavior
remain distinct from complete class/JAR byte identity.

[Deployment graphs](deployment-graphs.md) enable nested classic JAR/WAR/EAR members
only through explicit graph producers. The default single-JAR codec still rejects
them. Graph extraction retains metadata/resources and unresolved ownership slots,
not original class or compiled-archive payloads. Exact graph gates report both member
bytes and encoded archive identity; source and vendor ownership remain distinct.
