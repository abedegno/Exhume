# Measured compiler behavior

The native runner supports one measured Windows Flash8 executable under Wine;
its hash is in toolchains.json. Flash8 emits AVM1 when the document publish profile
selects SWF8 and ActionScript2. The runner sets both explicitly, clears per-document
PackagePaths, and installs the staged source + configured SDK as registry classpath.
A SWF version number alone does not identify the authoring compiler or its update.

Compilation depends on more than switches: the installed SDK/component definitions,
ASO cache, global classpath and, for authoring documents, font/style settings matter.
The small native runner uses no document-specific font substitution, quarantines the
prior SDK cache, rejects compiler diagnostics and restores cache/classpath on exit.
Use a dedicated prefix and declare/pin all other compiler dependencies in the project.
On cancellation or a native command failure, the runner stops **all processes in
that dedicated prefix** using its matching `wineserver -k`, waits with `-w`, and
only then restores registry/cache state. Do not share the prefix with other work.
Repeated cancellation is deferred during restoration; the outer project runner
waits for the supervisor rather than forcibly killing it mid-cleanup.
No compiler binaries, SDK source, fonts or activation mechanism are included here.

Recovery observations to remeasure for another compiler update:

- Declaration order, constructor initialization placement, temporary/local spelling,
  loop shapes and apparently dead source can change emitted AVM1. Do not replace
  source with assembly or patch emitted instructions merely to pass an exact gate.
- Generated component/bootstrap initializers and ordinary classes both count as
  executable code. A successful export is not proof that a requested source class
  was compiled rather than supplied by an existing component library.
- File/tag/class/action counts do not prove source coverage or behavior. Inspect
  every declared executable section and identify supplied vendor components.
- Successful syntax publication is weaker than a live result. An unchanged modding
  baseline must still reproduce the exact target when that is its intended contract;
  a meaningful source change must reach the final packaged/running artifact.

The optional owned AS2 fixture was compiled natively in two variants; each new
string appeared in its fresh output, and invalid source was rejected. This measures
source publication and failure handling, not all SDK features or ActionScript behavior.
