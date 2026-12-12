# Classic JVM recovery profile

User approved the first Java contribution after the assessment: pinned historical
javac/ECJ compilation, mechanical line recovery, raw class comparison and fresh JAR
packaging, with separate exact and editable modes. JiBX, relocation and deployment
archive graphs are follow-ups. Implement inline with one fresh final review.

Use Python3.11 standard library and project-supplied JDK11+ launcher host, historical
compiler JAR and platform JAR. Historical compiler and host are distinct identities.
The measured scope is Java5/6 javac and ECJ, classic non-signed JARs (stored/deflated,
no ZIP64 or nested deployment archives). No application/compiler/SDK payloads bundled.

Approach: port small owned generic ZIP/line helpers and isolated compiler launchers;
write project-neutral configuration and staged source compilation. Copying the old
application orchestration would retain fixed module names, paths and frozen source
hashes. A documentation-only contribution would omit the tested reusable machinery.

A project manifest declares current source roots, resources, metadata-only JAR layout,
and hash-pinned host/compiler/platform/runtime/classpath inputs. No arbitrary compiler
options or project output driver: compile staged .java files with fixed source/target,
debug, encoding and explicit classpaths. Package only fresh class outputs and declared
resources. Validate class inventories including nested classes and SourceFile groups.

Extraction is one-time: preserve non-class resources and ZIP metadata; discover a
reproducible compression recipe by full byte comparison. Refuse unsupported inputs.
No stored original code or compressed application payload fallback. Exact gate compares
raw class inventory/bytes AND complete archive bytes. Editable mode compiles current
source without old source fingerprints, and accepts changed class sizes/metadata.
Both reject missing/extra classes relative to declared layout; inventory edits are
explicit layout changes. Output lives in <build>/jvm-classic/.

Attempt bookkeeping is authoritative: receipts need a matching successful journal
and no invalidation marker naming their attempt ID. Failed
preflight preserves possible inputs but invalidates old receipts. Protect all declared
source/tool/dependency/reference/layout paths before canonical cleanup. Snapshot staged
and original source, resources, metadata and pinned tools before/after compilation.
A project declaration is not an adversarial attestation or complete source coverage
proof; runtime behavior remains untested. Code must not be read from the reference
by the compiler/packager; only separate comparison/extraction commands read it.

Line recovery is a candidate-only CLI/library: make lexical probes; read javap method
instruction/line reports; project source lines, preserving semantic deprecated Javadoc
and refusing unsupported preprocessing. Never rewrite compiler output. The fresh raw
class/archive gate accepts candidates; normalized instruction equality is diagnostic.

Synthetic tests require no proprietary dependencies. Optional local qualification uses
owned tiny sources with actual javac and ECJ, two repeat builds, changed source and
invalid syntax; the line probe must recover a raw-exact class. CI exercises pure tests.
