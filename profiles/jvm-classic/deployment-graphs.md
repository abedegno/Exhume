# Source dependency graphs and deployment archives

Use `[jvm] graph = "graph.json"` instead of `manifest` for a complete graph build.
The two entry points are mutually exclusive. Existing schema1/2 Java manifests and
single-JAR commands stay unchanged. Graphs use the
[example configuration](examples/deployment/exhume.toml) and
[example graph](examples/deployment/graph.json). They build every reachable node in
fresh dependency order; missing references, cycles and unused nodes reject before
compilation. Limits are64 nodes and longest dependency/packaging depth8.

## Node declarations

The graph has exactly `format: "exhume-jvm-graph-v1"`, `nodes` and `target`. Names
use letters/digits/underscore/hyphen and start with a letter. The target is an archive.
All local paths are relative to the project root, not to the graph/module JSON file.

A **module** has `manifest` and `dependencies`. The manifest is the existing Java
schema1/2 format, with current source/resource/layout roots and pinned compiler inputs.
Dependencies name module or supplied-JAR nodes. Their fresh transitive artifacts are
injected into the compiler classpath in build order, separately from static supplied
classpath pins. Do not manually hash-pin old graph outputs in module manifests.
Module builds retain normal compiler/transform receipts and evidence. Generated class
ownership follows JiBX and relocation records through to selected archive members.

A **supplied** node has `type` (`jar`, `war` or `ear`), `role` (`vendor` or
`compile-only`) and an `artifact` file pin with absolute path/SHA-256. It is copied
into the current attempt and labelled `supplied-vendor` or `supplied-compile-only`,
never recovered-source credit. Only JARs are compiler dependencies; compile-only
artifacts cannot be packaged. A declaration does not prove vendor rights, ownership
or runtime availability. Supply those independently. The reference deployment itself
cannot be used as a compiler/build dependency.

An **archive** has `type` (`jar`, `war`, `ear`), a metadata `layout`, a `resources`
directory and a `members` mapping. Every producer is either `{"node":"lib"}` for
that node's whole encoded artifact, or `{"node":"app","entry":"web/App.class"}`
for a selected decompressed member. The whole-artifact destination suffix must match
its type; selected class paths must retain their original relative suffix. This
allows ordinary `WEB-INF/classes/` payloads as well as `WEB-INF/lib/*.jar` and EAR
WAR/JAR members, without copying original application classes as resource fallbacks.

Every non-directory layout entry must have exactly one owner: a current resource or
an explicit member producer. Resources cannot supply `.class`, `.jar`, `.war` or
`.ear` files. Unknown ZIPs remain unsupported. Duplicate/overlapping inventories,
unsafe paths, missing selected entries and linked inputs/outputs reject the build.
Resources are opaque project data; suffix classification is not universal executable
content detection. This packager does not validate JavaEE descriptors, classloader
resolution, service registration, duplicate class definitions across dependencies or
application-server behavior.

## Extract layouts and ownership templates

```sh
python3 profiles/jvm-classic/tools/jvm.py extract-deployment /path/to/original.ear \
  --output /path/to/new-project --type ear
```

The destination must be fresh. Recursive extraction qualifies classic archive recipes
and writes only `graph.json`, layouts and noncompiled resources. No original class or
nested compiled archive is saved as a build input. Class members refer to the missing
`ASSIGN_SOURCE_NODE`: add your actual source modules and assign those members before
building. The template deliberately cannot build unchanged. Nested archives become
archive nodes; replace these with explicit module/supplied producers where appropriate.
Extraction is bounded at64 nodes, depth8 and128MiB aggregate expanded contents, plus
the classic codec's64MiB encoded/expanded per-archive limit. Unsupported ZIP64,
signed/encrypted/split archives and EOCD signatures inside comments remain excluded.

For source modules, create ordinary manifests from [java.json](examples/java.json),
with explicit project-relative roots, for example `lib/src`, `lib/resources` and
`lib/layout.json`. Use your source module's matching JAR layout. For an unpacked WAR
class group, the intermediate module JAR need not correspond to an original shipped
JAR: visible class/resource members can be checked without inventing a historical
whole-JAR identity claim for that intermediate artifact.

## Build, compare and preserve evidence

Use the same shared `build`, `match`, `verify`, `merge` and `gate` commands as the
[single-JAR profile](README.md). `build`/`gate game` publish editable deployments;
other gates freshly build and compare the final reference bytes. `merge` records
deployment acceptance. Nothing runs the web application or starts a server.

Outputs live in `<build>/jvm-graph/`. Each build has stable, unique
`attempts/ATTEMPT/` paths, fresh module artifacts, supplied copies, module receipts
and any historical-step evidence. Previously successful output is never reused as a
new dependency. Failed attempts remain for diagnosis but have no current acceptance.
Canonical `application.jar|war|ear`, `build.json`, `gate.json` and `accepted.json`
are published only on the appropriate successful path. Journals and invalidation
markers follow the existing `jvm_project.receipt_current` currency protocol.

All graph/module source roots, definitions, resources, layouts, configuration and
pins are snapshotted/rechecked. Malformed declarations still protect known input
paths before bookkeeping/cleanup. Each completed dependency artifact is sealed by
its bytes throughout the attempt. This is consistency checking of trusted compiler
and tool inputs, not hostile process/filesystem confinement or attestation.

Exact mode compares literal final bytes and reports member hashes and raw classes at
every packaged archive level, recursively. Whole graph nodes packaged as members
also get explicit whole-file identity results. A module used only for compilation
or selected members has no whole-JAR identity claim without a whole reference
occurrence; selected visible members are verified at their containing levels. Two
reference occurrences of one whole graph node must agree, otherwise use distinct
versioned nodes. Decompressed equality cannot compensate for different outer encoding.

Receipts label source-built modules, generated selected classes, declared resources,
assembled archives and supplied artifacts separately. They always mark complete source
coverage and runtime testing false. Byte identity does not prove that every first-party
class was recovered, that supplied libraries are vendor-owned, or that the application
works. Graph outputs are limited to128MiB aggregate encoded artifacts; source/resource
snapshots to128MiB; each archive to64MiB. These bounds favor contained recovery jobs.

## Owned qualification fixture

The [dependency](examples/deployment/Values.java) and
[consumer](examples/deployment/App.java) are original build-only Java sources. The
optional native test compiles them with unchanged historical javac, packages the web
class plus dependency JAR into a WAR and then an EAR, repeats raw-exact builds and
changes the dependency constant. The edited value appears in both the dependency
JAR and the consumer's inlined class inside the final EAR. No servlet container or
runtime correctness is inferred.

```sh
EXHUME_JVM_CONFIG=/absolute/local/compiler-pins.json python3 -m unittest profiles.jvm-classic.tests.test_graph_native
```
