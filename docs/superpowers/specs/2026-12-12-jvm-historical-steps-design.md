# Historical JVM build steps

User approved merging the first Java profile and adding pinned Jar Jar relocation
and JiBX binding/generation, preserved before/after outputs, explicit ownership and
synthetic/raw class/JAR acceptance tests. Keep inline execution and one fresh final
review. No repeated plan approval; no Java transformation PR merge without instruction.

Extend jvm-classic with schema2 manifests: schema1 remains unchanged, schema2 adds
ordered `transforms`. Steps are typed `relocate` or `jibx`, never arbitrary commands.
Each declares its Java executable, runtime file pins, tools and classpath file pins.
A relocation step declares one Jar Jar JAR and non-overlapping from/to package
prefixes; every input class maps exactly once and every final class is accounted for.
A JiBX step declares a staged project-local UTF8 definition, exact modified and
newly generated class names; it may neither remove ordinary classes nor modify
undeclared classes. Reject duplicate ownership, unsafe names, output/input overlaps,
unknown fields, XML external entities/DOCTYPE/includes and incomplete output sets.

Compile current source first, validate original class/SourceFile associations, then
run unchanged pinned historical tools on private copies. Preserve compiler output,
each intermediate class tree, relocation input/output JARs or staged XML, logs,
commands, pins and hashes under evidence/ATTEMPT. Verify inputs/pins/previous trees
before and after steps; all final classes must match their internal names. Never
edit class payloads in the Python adapter or reuse reference application payloads.

Exact gates still compare raw final classes AND complete JAR bytes; editable mode
uses fresh current source/definitions without original source hashes. Receipts record
per-step before/after inventory hashes and generated/modified/mapped ownership,
pointing to retained evidence. Publish evidence only after the pipeline succeeds;
failed attempts invalidate acceptance as before. Reference archives remain separate
comparison inputs. Tool/definition changes or failures invalidate the full attempt.

Support one or several ordered steps with a small explicit cap. No WAR/EAR graphs,
automatic downloads/tool installation, arbitrary processors or runtime/source-coverage
claims. Tools/runtime are project supplied; one actual measured qualification uses
Jar Jar1.1 and JiBX1.1.5/BCEL5.1 with owned fixtures, no bundled third-party payloads.
