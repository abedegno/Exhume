# Flash/AVM1 recovery lessons

The [Flash8 profile](../profiles/flash-avm1/README.md) separates compiler-produced
application actions from preserved passive visual assets. This extends Exhume's
existing exact-link/modding distinction to a container whose original drawings,
font outlines, images and timeline placements need not be reconstructed as source.
It does not expand the DOS/firmware runtime harness into a Flash emulator.

The reusable contribution came from a source-recovery project with two native
Flash movies. The generic linker reproduced their complete files literally and
kept 93/42 distinct publisher action origins. The fixtures and optional publisher
integration in Exhume are newly authored; application/SDK data stay external.

Three checks are complementary:

1. **Exact bytes:** literal complete target identity, including compression and tags.
2. **Fresh action provenance:** every executable section copied unchanged from the
   current declared publisher's output, without original-code fields in assets.
3. **Editable result:** change one of two equal actions, or grow its code, and confirm
   that the intended delivered artifact actually contains the changed section.

None alone proves complete source coverage, a trusted driver's honesty or live
behavior. Keep those as explicit independent claims. This profile always marks
complete-source-coverage and runtime-testing false; projects must supply their own
compiler/dependency attribution and execution evidence.

Do not choose a modding action by its original digest: identical action bytes at
several positions need different bindings. Match semantic linkage and timeline
context, reject missing/extra/ambiguous bindings, then validate the actual output
against the exact selected publisher sections. Source changes should not require
updating recovery fingerprints just to compile.

Before reporting a negative test as protection, give it an otherwise valid movie
and assert the intended rejection. A test missing required headers can pass without
reaching the nested code/asset boundary it was supposed to exercise.

For Wine toolchains, isolate process environment and stage current source. A cache
or global classpath from a previous job can invalidate a compiler experiment. Lock
the dedicated prefix and restore state even after an intentionally failed compile.
Never bundle proprietary compiler/SDK files with the profile.
