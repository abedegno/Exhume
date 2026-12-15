# Measured Java compiler recovery

The compiler JAR, platform classes, launcher host/runtime, source/target levels,
debug flags, classpath and source forms all matter. A class major version alone
does not identify the compiler release. This profile deliberately keeps host and
historical compiler identities separate: LegacyJavac loads the historical javac
namespace child-first rather than delegating to the host compiler. LegacyEcj loads
the supplied Eclipse batch compiler. Both print their actual origin and propagate
compile failures. Launchers are owned source and are fingerprinted with the runner.

The measured local cases are Sun javac6 with Java6 platform classes and ECJ3.2.1
with Java5 platform classes. The analysis/launcher JDK is21; historical compilers
remain unchanged. These measurements do not qualify every JDK, ECJ update or API.
Pin the complete applicable installation and remeasure for another combination.

Try mechanically before spending model effort: existing decompiler output, a small
bounded ensemble, native declaration/constructor forms and compiler-guided source
line projection. The first contribution includes line projection, not the full
application hypothesis/agent engine. An instruction-level match does not establish
constant-pool, local-variable, frame, annotation or other class-attribute identity.
Only fresh raw class comparison accepts an exact source candidate.

A source file can emit many named/anonymous/nested classes. Combine their native
line anchors and recompile the entire adopted group. Recovering line numbers does
not recover historical spelling/comments. Preserve semantic deprecated-Javadoc
markers: stripping a comment can change an emitted attribute. Unicode preprocessing,
loop headers and conflicting coordinates need measured lexical treatment rather
than blindly adding blank lines. The projector refuses unsupported cases.

The native owned fixture qualifies repeated source builds, a delivered string edit,
invalid-source rejection and raw-exact outer/nested class recovery for each selected
compiler. It does not qualify full library coverage, annotation processors, runtime
behavior or literal original source. See [the profile](README.md) for the replay.

[Historical steps](historical-steps.md) now qualify an owned JiBX1.1.5/BCEL5.1
binding followed by Jar Jar1.1 relocation. The binder uses a separately supplied
Java8 runtime; the compiler and relocation host remain the measured JDK21 host.
Generated factory/access classes have empty SourceFile strings, accepted only by
historical-output inspection. Original compiler class inspection stays unchanged.
These are unchanged tool invocations, not Python class-payload rewrites. Pins and
all before/after bytes are retained separately from final class/JAR acceptance.

Real source-build integration additionally qualified historical javac6 with
`-source 1.3 -target 1.2 -g:none`, emitting class major46. The manifest admits that
specific legacy pair; unqualified cross-pairs such as1.3/1.5 or1.5/1.2 stay rejected.
An owned native fixture independently compiles the flags, repeats raw class/JAR
identity, and verifies an editable change. An emitted Java1.2 format is not evidence
that the authoring compiler was JDK1.2: pin source level, target level and debug
metadata separately from the compiler itself.

A private real-application qualification reproduced a source dependency JAR and
its containing WAR, plus a separately relocated library, against an independent
accepted build and original locked bytes. An isolated source edit reached the final
WAR and failed exact acceptance; restoration recovered the baseline. The relocated
case used unchanged pinned Jar Jar1.0. This qualifies those measured inputs and flags,
not arbitrary compiler/relocator substitutions, complete source coverage or runtime
behavior. Application sources, assets, manifests and replay evidence remain external.
