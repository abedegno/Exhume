# Legacy javac Level Implementation Plan

> **For agentic workers:** use superpowers:executing-plans inline, one fresh final review, one grouped material-fix pass.

**Goal:** Admit and qualify measured source1.3/target1.2 builds found in real recovery.
**Architecture:** Small validator extension, owned native fixture, private application replay.
**Tech Stack:** Python3.11 standard library and existing pinned historical javac.
**Spec:** docs/superpowers/specs/2026-12-13-legacy-javac-level-design.md

## Global Constraints
- Existing source/target1.5/1.6 matrix unchanged; only pair(1.3,1.2) added.
- No class payload changes, compiler patches, reference reuse or application files in Exhume.

## Review Focus
- Invalid cross-pairs must stay rejected; real source compiles to expected major46.
- Native test is independent from manifest validation; raw class/JAR gates remain unchanged.
- Application replay/edit evidence must not leak into the public feature tree.

### Task 1: Validator and qualification
- [x] Write pair-admission/rejection and owned native exact-repeat/edit tests; observe RED.
- [x] Admit only the measured additional pair; run synthetic/native tests GREEN.
- [x] Run private real relocated JAR and reports WAR repeated exact builds and edit proof.

### Task 2: Contribution
- [x] Document measured flag/metadata lesson, supplied compiler scope and runtime limits.
- [x] Run complete JVM normal/-O/native suites, regressions, repocheck and diff checks.
- [x] Fresh read-only review, one material-fix pass; push generic draftPR, leave unmerged.
