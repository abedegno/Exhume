# Historical JVM Steps Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans inline, one final fresh review and one grouped material-fix pass.

**Goal:** Add declared historical Jar Jar and JiBX steps to fresh Java builds.
**Architecture:** Typed transform library; schema2 runner integration with retained
class/evidence trees; owned synthetic/native fixtures and documentation.
**Tech Stack:** Python3.11 standard library and project-supplied unchanged Java tools.
**Spec:** docs/superpowers/specs/2026-12-12-jvm-historical-steps-design.md

## Global Constraints
- Schema1 stays compatible; schema2 adds ordered typed transforms, maximum8 steps.
- No Python class payload edits/reference fallback/arbitrary output drivers.
- Pins, staged definitions, complete inventories and actual modified/generated sets close each step.
- Final raw class/full JAR gates and explicit unproven runtime/source coverage remain unchanged.

## Review Focus
- New step pins and definition paths must be protected before bookkeeping/cleanup (Task2).
- Output aliases, wrong inventories or mutation of prior evidence invalidate the attempt (Task1).
- JiBX definitions cannot silently include external/unpinned XML inputs (Task1).
- Renamed/generated classes must keep correct internal names and declared ownership (Tasks1/2).
- Failed transforms leave no current acceptance or partially published evidence (Task2).

### Task 1: Typed historical adapters
**Files:** tools/jvm_transforms.py and tests/test_transforms.py in profiles/jvm-classic.
**Interfaces:** declarations(root,steps)->(pins,input_paths); apply(root,steps,before_dir,
evidence_dir,environment,timeout,run)->(classes,records). The run callback has the
existing _run(command,cwd,environment,log,timeout) signature.
- [x] Write failing tests for relocation mappings/collisions, JiBX ownership/XML,
  actual process outputs, wrong/missing/extra classes, pins/mutations and symlinks.
- [x] Observe missing module RED, implement typed adapters, run tests GREEN.
- [x] Commit adapter milestone.

### Task 2: Runner integration and native qualification
**Files:** jvm_project.py, tests/test_project.py and test_transform_native.py.
- [x] Write schema2/pin-overlap/evidence/failure regressions; observe RED.
- [x] Integrate declarations into preflight/journal safety/snapshots; run transforms
  after ordinary compiler validation, preserve evidence by attempt, record all hashes.
- [x] Qualify real Jar Jar1.1 and JiBX1.1.5 with original tiny owned source/XML,
  repeat raw class/JAR builds, changed source, and failure/tampering cases.
- [x] Run native-enabled and synthetic normal/-O suites; expect PASS; commit.

### Task 3: Contribution
**Files:** examples, compiler/linker/profile docs and relevant skill notes.
- [ ] Document schema2, declared ownership, retained evidence, supplied dependencies,
  supported XML subset and measured tool/runtime compatibility; no rights assumptions.
- [ ] Run existing Java/Flash/common regression checks, repocheck and diff checks.
- [ ] Fresh read-only whole-branch review; one grouped material-fix pass RED→GREEN.
- [ ] Push and open draft PR; verify tested head and CI. Leave unmerged.
