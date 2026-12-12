# Flash 8 / AVM1 contribution

User-approved first contribution: generalize the measured CoreFirst Flash work into
an Exhume profile. Ship tooling, synthetic fixtures and measured notes only. Keep
application sources/assets, proprietary compilers, SDKs and installed Wine prefixes
outside Exhume. Flex/AS3 and the JVM comparator are separate later contributions.

Support a measured SWF8 FWS/CWS subset: strictly parse supported tag envelopes;
extract primitive passive visual/font assets and typed placement/container data;
link complete unchanged action sections from fresh publisher output. Bind by class
linkage and timeline/frame/placement, not historical instruction hashes. Duplicate
identical actions remain independently editable. Anonymous code-bearing authoring
symbols use explicit order and require layout updates if added/removed. Reject
unknown mixed/executable tags, malformed input and ambiguous/missing/extra bindings.

Keep exact and editable builds separate. Exact acceptance requires literal complete
file identity, not merely class/action counts or decompressed equality. Editable
builds allow code growth, including larger tag envelopes, without recovery source
hash updates. Both record precise provenance for emitted action sections. A fresh
publisher output does not prove a project-owned driver's complete source coverage;
state that limit separately from exact-file identity, freshness and live execution.

Use project-owned JSON manifests with input roots, pinned tools/dependencies,
publisher argument vectors, typed asset layout and catalogue. Stage current source
in a private fresh build directory; invalidate stale acceptance on every attempt using a matching successful attempt journal; reject
source/tool/asset changes during publication. Do not supply reference bytes to the
publisher command. Its arbitrary driver remains project-trusted, not sandbox-proven.

Add a small Flash8/Wine JSFL publisher for owned timeline ActionScript fixtures.
Require a dedicated normally initialized prefix; serialize access and restore SDK
cache and registry classpath on every exit. No installation/activation automation,
font substitution or claims of headless Flash execution. Larger authoring documents
remain project-owned publishers using the same manifest/receipt boundary.

Expose profile CLI inspection/extraction and shared build/match/verify/merge/gate
whole-movie dispatch. Unsupported per-function/OMF operations must not fall through
to DOS behavior. Tests use original synthetic data; optional native tests require a
user-supplied Flash8 installation. No Flash emulator/runtime-equivalence claim.
