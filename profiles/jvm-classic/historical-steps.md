# Historical relocation and binding steps

Schema2 extends [the JVM manifest](examples/java.json) with an ordered `transforms`
list (one to eight steps). Schema1 stays unchanged. The
[historical example](examples/historical-java.json) binds an
[owned class](examples/Record.java) using [owned XML](examples/binding.xml), then
relocates its package. Copy the Java file to `src/owned/Record.java` in your project.
The final JAR layout names the `moved/` classes. Every path/hash in the example must
be replaced; the listed dependencies are illustrative, not a complete installation.

Each step supplies its own pinned Java executable, `runtime` files and `classpath`
JARs. These can differ from the compiler host: local qualification used JDK21 for
javac/Jar Jar, and an existing Java8 runtime for JiBX1.1.5/BCEL5.1. That qualifies
these measured combinations, not every newer runtime, compiler or library update.
Declare the complete applicable tool/runtime/parser dependencies. No installation,
download, application archive or third-party tool payload is included here.

## Relocation

A `relocate` step has `java`, `runtime`, `classpath`, a pinned `tool` JAR and
`prefixes` with `from`/`to` package directory names ending in `/`. Only plain Java
identifier components are supported. Source prefixes and target prefixes must each
be non-overlapping; every input class must match exactly one source prefix. The
adapter generates Jar Jar rules, puts all fresh input classes into an input JAR,
and invokes the unchanged tool's `process` command. Arbitrary rules/commands,
partial class selection, zapping and resource relocation are unsupported.

Output names must match the complete mapped inventory and each internal class name.
Both JARs, rules, log and output classes are retained. Python never edits class
payloads: namespace changes are the measured historical tool's output.
`classpath` pins are recorded/checked, but Jar Jar's fixed `-jar` invocation does
not use them as an application classpath.

## JiBX binding/generation

A `jibx` step has `java`, `runtime`, `classpath`, an ordered nonempty `tools` list,
a project-local `definition`, and exact `modified`/`generated` class-name lists.
Tools include the unchanged binding compiler plus its runtime, BCEL and applicable
parser/support dependencies. Invocation uses a private copy of the current classes,
then declared classpath JARs, then tool JARs, followed by `org.jibx.binding.Compile -l`
and the staged definition. Compiler and step classpaths are separate declarations.

The binding definition is at most1MiB, UTF8, with a `binding` root. DOCTYPE, entity
declarations, XML includes, other encodings and linked/escaping inputs are refused.
This small standalone-definition subset deliberately excludes precompiled/external
binding graphs. Classpath code and tools remain trusted project inputs, not a
filesystem/network sandbox or complete dependency-ownership proof.

Generated names must be absent before binding, modified names must already exist,
and the lists must be unique/disjoint. No input class can disappear; newly generated
classes and actual changed input bytes must match the declarations exactly. The
measured JiBX generated helpers contain an empty `SourceFile`; historical-output
inspection permits that narrow case without weakening ordinary javac SourceFile
association checks. Generated classes earn explicit tool-generated ownership, not
literal recovered Java source credit.

## Evidence and final acceptance

Compilation first validates ordinary classes and their SourceFile groups. The
pipeline preserves that class tree, runs each step on separate private outputs,
and checks original sources, definitions, supplied pins, compiler classes and all
prior step evidence after each tool. Duplicate/unsafe archive names, missing/extra
classes, invalid names, symlinks and changed prior artifacts reject the attempt.

After the final class/JAR gate succeeds (or an editable publication completes),
artifacts move to `<build>/jvm-classic/evidence/ATTEMPT/`:

- `compiler/`: untouched compiler class outputs.
- `01-jibx/classes/`, etc.: each complete intermediate class tree, staged XML/log.
- `02-relocate/`, etc.: input/output JARs, generated rules, log and class tree.

The receipt records compiler source groups, each step's before/after class hashes,
mapping or modified/generated ownership, commands, pins and a closed evidence file
hash inventory. `jvm_transforms.verify_evidence(report)` independently checks the
retained inventory/hashes; it is consistency checking, not adversarial attestation or
a replay of the tools. Recorded commands contain the original private working paths.
When manually replaying a tool, use disposable copies, not retained accepted evidence.

Failed transforms or final identity mismatch never publish their partial evidence
or earn acceptance. A failure while publishing receipts can leave orphan evidence
from a completed pipeline; it is not accepted without the current successful attempt
bookkeeping. Existing successful attempts' evidence remains available. Current
receipt checks still use journals/invalidation markers; they do not replace evidence
integrity checking. A fresh `verify` rebuilds the full declared pipeline.

Exact mode compares all final raw classes AND the complete encoded JAR. Editable
mode permits current source/definition edits without old source hash changes. Both
close final layout inventories. Neither proves runtime behavior, complete source
coverage or ownership of supplied classpath libraries. Nested deployment archives
and source-built dependency graphs are available through the separate
[deployment graph entry point](deployment-graphs.md).

## Qualification

```sh
EXHUME_TRANSFORM_CONFIG=/absolute/local/config.json python3 -m unittest profiles.jvm-classic.tests.test_transform_native
```

The optional config has `compiler` (a JVM toolchain object), `jibx` and `relocate`
(step objects with existing local tool pins). The fixture supplies its own standalone
XML and owned class names. It compiles source, runs JiBX1.1.5 then Jar Jar1.1, repeats
raw-exact class/JAR builds, edits source/definition, rejects an include and detects
retained-evidence tampering. Pure CI uses owned synthetic hosts for failure and
ownership boundaries. No runtime application result is claimed.
