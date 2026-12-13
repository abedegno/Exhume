# JVM dependency graphs and nested deployment archives

User approved source-built dependency order, explicit source/generated/vendor ownership,
fresh nested JAR/WAR/EAR packaging and member/full-archive verification. First owned
milestone: two source modules in a WAR, then EAR, with a dependency edit reaching the
final deployment. Execute inline with one fresh final review; publish draft PR, no merge.

Keep existing schema1/2 single-JAR manifests unchanged. Add `[jvm] graph` as a separate
entry point (mutually exclusive with manifest), with format `exhume-jvm-graph-v1`,
nodes and target. Maximum64 nodes/depth8. Reject cycles, missing references, unused
nodes, invalid names and output/input overlaps before compilation/cleanup. Node kinds:
- module: existing project-relative Java manifest and explicit dependencies on module
  or supplied nodes. Compiler classpaths receive freshly built transitive dependencies.
- supplied: pinned classic artifact, type jar/war/ear, role vendor or compile-only.
  Only JARs can be compiler dependencies; compile-only artifacts cannot be packaged.
- archive: classic jar/war/ear layout/resources and explicit member producers. A member
  is a whole node artifact or a selected entry from that artifact; no compiled class or
  nested archive may silently enter as an opaque resource.

Generalize the classic archive codec only behind an explicit nested option. Default
single-JAR rejection of nested archives stays. Keep bounds/metadata-only recipes and
literal roundtrip qualification; ZIP64/signed/encrypted/split archives and ZIP-comment
EOCD limitations remain unchanged. A bounded recursive extractor creates only layouts,
noncompiled resources and an ownership template with unresolved source placeholders.
It never saves original classes or nested compiled archives as build inputs.

Graph attempts live under <build>/jvm-graph with authoritative journals/invalidation
markers. Child module attempts and artifacts remain at stable per-attempt paths.
Capture original sources, definitions, tool/runtime/dependency pins, layouts/resources
and graph/config metadata before building and verify throughout. Retain failed attempts
for diagnosis without current acceptance. Never reuse old child outputs as dependencies.

Exact mode compares top-level literal bytes, decompressed member inventories/bytes and
all packaged nested archive bytes. A module JAR used only as a compiler dependency or
unpacked entry source has no historical full-JAR identity claim unless packaged whole;
visible selected member bytes are checked at their containing level. Receipts distinguish
fresh source modules, tool-generated classes, declared resources and supplied artifacts.
Vendor ownership, complete source coverage, JVM/JavaEE behavior and a complete runtime
read set remain unproven. Compiler/SDK/runtime/app payloads stay project-supplied.
