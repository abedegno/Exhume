# Classic JVM Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans inline; one final fresh review, one material-fix pass.

**Goal:** Contribute the reusable first Java recovery profile to Exhume.
**Architecture:** Metadata-only JAR recipe + fresh payload writer, isolated pinned
compiler runner and whole-archive gate, candidate-only source-line projector.
**Tech Stack:** Python3.11 standard library, project-supplied JDK11+ host and javac/ECJ.
**Spec:** docs/superpowers/specs/2026-12-12-jvm-classic-design.md

## Global Constraints
- Java5/6 measured compiler scope, classic stored/deflated JARs, no ZIP64/signed/nested archives.
- No reference class reuse, compiler patches, output edits or proprietary/application fixtures.
- Raw class identity, whole archive identity, source coverage and runtime are separate claims.
- Exact/editable modes consume current source; receipts require matching successful attempt journal.

## Review Focus
- Duplicate/traversing/linked ZIP members or changed compression must fail closed (Task1).
- Missing/extra nested classes and normalized-only matches never earn exact acceptance (Task2).
- Failed preflight/compile/timeout invalidates prior acceptance without deleting declared inputs (Task2).
- Compiler host substitution, inherited JVM options and changed pins must be rejected/isolated (Task2).
- Source-line projection preserves literals/compiler-semantic comments and never accepts itself (Task3).

### Task 1: Fresh JAR packaging
**Files:** tools/{jvm_archive,locked_zip}.py, tests/test_archive.py under profiles/jvm-classic/.
**Interfaces:** extract(data,resources)->layout; compose(layout,resources,classes)->bytes;
compare_classes(reference,classes)->dict. All inventories are closed dictionaries.
- [x] Write failing tests: exact stored/deflated roundtrip, changed classes, resource inventory,
  duplicate/escaping/nested/signed/encrypted inputs, independent class mismatch diagnostics.
- [x] Run test_archive: expected missing implementation RED.
- [x] Port owned ZIP writer and implement bounded metadata-only recipe extraction/composition.
- [x] Run test_archive: expected PASS; commit with plan/spec.

### Task 2: Source compiler and project gate
**Files:** tools/{jvm_project,jvm_io,jvm}.py, Legacy{Javac,Ecj}.java; tests/test_project.py.
**Interfaces:** build(cfg,exact=False,accept=False)->receipt; main(cfg,args,mode)->exit code.
Manifest schema documented in examples/java.json. Shared CLI uses object_model=jvm-classfile.
- [ ] Write failing project tests using an owned fake host that emits synthetic classes, then
  optional real host qualification; assert freshness, pins, staging, environment, failures,
  overlaps, stale acceptance, nested inventory and complete archive identity.
- [ ] Run test_project: expected RED missing runner.
- [ ] Implement snapshots, strict declarations, isolated launcher, class checks and atomic outputs.
- [ ] Run test_project: expected PASS; commit.

### Task 3: Mechanical line recovery
**Files:** tools/jvm_lines.py; tests/test_lines.py; optional native probe integration.
**Interfaces:** methods(javap_text)->dict; probe_source(source)->str;
project(source,original,probe)->str. Candidate-only CLI probe/project accepts explicit reports.
- [ ] Write failing projection tests including malformed coordinates, literals, semantic Javadoc,
  loop-header grouping and optional real historical-compiler raw-equality replay.
- [ ] Run test_lines: expected RED missing module.
- [ ] Port owned lexical projector and method-report parser; no output patching.
- [ ] Run test_lines: expected PASS; commit.

### Task 4: Integration, qualification and contribution
**Files:** profile docs/examples, catalog, shared CLI dispatch, CI and relevant skills.
- [ ] Exercise common build/match/verify/merge/gate commands; expect correct whole-JAR dispatch.
- [ ] Document compiler observations, reproducibility boundaries, current-input pins and claims.
- [ ] Run profile normal/-O suites, optional real javac/ECJ qualification and existing regressions;
  run repocheck and whitespace checks; expect PASS or explicitly optional native skips.
- [ ] Fresh read-only whole-branch review. Fix material findings with RED→GREEN tests in one pass.
- [ ] Commit, push feature and open draft PR; verify remote tested commit and CI. Do not merge.
