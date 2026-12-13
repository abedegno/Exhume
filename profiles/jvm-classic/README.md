# Classic JVM source recovery

This profile compiles current Java source with a project-supplied, unchanged
historical javac or ECJ, packages fresh class payloads with a classic JAR recipe,
and separates editable publication from literal class/archive acceptance.
The measured compiler cases are Sun javac6 and Eclipse3.2.1, using Java6/Java5
platform libraries respectively, launched by a modern JDK. This is not a general
modern-Java, JVM verifier, signed-JAR, ZIP64 or deployment-archive implementation.

No compiler, platform/SDK classes, target archives or recovered application source
are bundled. The small owned test sources and generic helpers came from recovery
experiments; the application-specific module graph, locks and data remain external.
Use [compiler observations](compiler.md) and [packaging rules](linker.md) as the
starting point for a new toolchain qualification.

## Project setup

Copy [exhume.toml](examples/exhume.toml) and [java.json](examples/java.json) into a
separate project. Replace every example path/hash with your supplied files. The
manifest declares current source roots, resources, layout, timeout and compiler:

- `java`: JDK11+ launcher executable. The host and historical compiler are distinct.
- `compiler`: historical tools.jar or ECJ JAR; `kind` is `javac` or `ecj`.
- `platform`: matching historical bootclasspath JAR.
- `runtime`: extra pinned host/compiler runtime files, such as the host module image.
- `classpath`: pinned, supplied dependency JARs. Complete dependency/source ownership
  is a project responsibility. [Deployment graphs](deployment-graphs.md) add explicit
  fresh source-built dependencies and nested archive member ownership.
- `source`/`target`: `1.5` or `1.6`, plus the measured legacy pair `1.3`/`1.2`;
  `debug`: `all` or `none`; `proc_none`: whether
  this compiler supports and needs `-proc:none`. Older compilers can reject it.

Each pin is an absolute regular file path plus SHA-256. Declare all applicable host,
compiler and dependency inputs; the profile verifies declared pins before and after
compilation but cannot prove that the declaration covers every file a JVM reads.
Do not place the reference application in the compiler classpath. Arbitrary options,
annotation-processor configuration and custom output drivers are unsupported.

Source roots contain only `.java` files. Resources live separately. Current sources
are staged into a private build directory with explicit empty source/class paths;
ambient JVM option/classpath variables are not inherited. No source fingerprints
need updating after an edit. Project roots and outputs must not overlap any declared
input; linked inputs/outputs are rejected. The current class metadata reader is a
bounded classic class envelope/name/SourceFile reader with ASCII metadata names, not a JVM
bytecode verifier or a full modified-UTF-8 implementation.

## One-time JAR layout/resource extraction

From the Exhume checkout, with a project-owned target:

```sh
python3 profiles/jvm-classic/tools/jvm.py inspect /path/to/original.jar
python3 profiles/jvm-classic/tools/jvm.py extract /path/to/original.jar \
  --resources /path/to/project/resources --layout /path/to/project/layout.json
```

Outputs must be fresh. Only non-class resources are extracted; the recipe contains
ZIP metadata and a measured compression level, never original class payloads or
compressed payload fallbacks. Full literal round-trip measures the recipe. Unknown
ZIP layouts fail rather than silently normalizing away metadata. The declared file
inventory includes nested classes; adding/removing classes or resources requires
an explicit layout change. Resource bytes may be edited without old hash updates.
Resources are opaque project-supplied data, not a claim that all non-class files are
passive or that the archive has no other executable content.

## Build and accept

```sh
python3 tools/build.py --config /path/to/project/exhume.toml --all
python3 tools/match.py --config /path/to/project/exhume.toml --all
python3 tools/verify.py --config /path/to/project/exhume.toml --all
python3 tools/merge.py --config /path/to/project/exhume.toml --all
python3 tools/gate.py --config /path/to/project/exhume.toml exact
python3 tools/gate.py --config /path/to/project/exhume.toml game
```

These operate on the whole JAR. `build` and the legacy `gate game` alias publish
editable output; they do not execute Java. Other listed commands freshly compile,
compare every raw class and the entire encoded archive against `[binary] image`
and `sha256`. `merge` records JAR acceptance, not DOS symbols. OMF selectors/flags
are rejected. Classes with SourceFile metadata are checked against declared source
paths; this association does not prove complete source coverage or recover comments.

Outputs in `<build>/jvm-classic/` are `application.jar`, `compiler.log`, `build.json`,
plus `gate.json` after exact success and `accepted.json` after exact merge. The
reserved `.lock`, `attempt.json` and `invalidation-*.json` coordinate builds. A receipt is current only
when its attempt ID matches a successful journal status (`PUBLISHED`, `EXACT_FILE`
or `ACCEPTED`; acceptance requires `ACCEPTED`) and no invalidation marker names its
attempt. Use `jvm_project.receipt_current(folder, receipt)` for the currency check;
this checks bookkeeping, not artifact integrity or runtime behavior. Failed preflight
preserves existing bytes that may have become declared inputs. It journals `FAILED`
when journal paths are safe; otherwise an exclusive new invalidation marker retires
prior receipt IDs without replacing the protected journal/input. Preserve these
markers while the old receipts/journal remain. Reserved bookkeeping may add such a
marker to an existing managed output directory even when its use as an input is
rejected; no preexisting input file is overwritten.
Later compilation failures remove canonical outputs/receipts and journal `FAILED`.
Compilation is stateless with respect to shared SDK/cache configuration; on deadline,
the runner stops its compiler process group, reaps the host and rejects the attempt.

Receipts always mark `complete_source_coverage=false` and `runtime_tested=false`.
Fresh compiler output, raw class identity, whole-file identity, ownership of supplied
dependencies and runtime behavior are separate claims. An editable build does not
establish behavioral equivalence. Test the delivered application independently.

## Mechanical line recovery

Compile the decompiler seed first. Stop once raw class/JAR equality succeeds. If
instruction shapes agree but line tables differ, use a lexical compiler probe:

```sh
python3 profiles/jvm-classic/tools/jvm_lines.py probe /path/to/Main.java \
  --output /path/to/disposable-probe/Main.java
```

Compile that probe with the same pinned compiler/settings in a separate project
copy. Run the analysis JDK's `javap -v -p -c -l -classpath ARCHIVE CLASS` against the
original and probe JAR for **every class emitted by that source file**, writing one
report per class. Then project a new candidate, without overwriting current source:

```sh
python3 profiles/jvm-classic/tools/jvm_lines.py project /path/to/Main.java \
  --original /path/to/main-original.txt --original /path/to/inner-original.txt \
  --probe /path/to/main-probe.txt --probe /path/to/inner-probe.txt \
  --output /path/to/candidate/Main.java
```

For complete one-line loop headers, probe's optional `--for-headers` keeps header
lexemes together and later token coordinates stable. Unsupported/multiline/brace
cases remain ungrouped. The projector preserves literals and normalized compiler-
semantic `@deprecated` Javadoc; other comments are omitted. Only narrowly supported
Unicode character escapes are accepted. This is a candidate generator: normalized
instructions, pool-index masking or projected lines never establish acceptance.
Compile and run the full raw gate after adopting a candidate; preserve/rollback
previously exact groups if any class regresses. Bound alternative decompilers and
agent repairs to the remaining source units. No model/cost ranking is assumed.

## Tests

```sh
python3 -m unittest discover -s profiles/jvm-classic/tests -t .
python3 -O -m unittest discover -s profiles/jvm-classic/tests -t .
EXHUME_JVM_CONFIG=/absolute/local/config.json python3 -m unittest profiles.jvm-classic.tests.test_native
```

Optional config is `{"toolchains": [TOOLCHAIN_OBJECT, ...]}` using the manifest's
same toolchain schema. It supplies existing tools only; no installs occur. Native
tests compile owned outer/nested classes, repeat exact builds, edit output, reject
invalid source and recover all raw class bytes through the line probe. Pure CI uses
an owned synthetic host for orchestration plus standalone archive/line tests.
Schema2 adds [declared Jar Jar/JiBX historical steps](historical-steps.md), preserving
all compiler/intermediate outputs and explicit generated/modified ownership.
[Deployment graphs](deployment-graphs.md) build source dependencies and nested
JAR/WAR/EAR payloads. Live execution remains unproven.
