# JVM Deployment Graph Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: use superpowers:executing-plans inline, one fresh whole-branch review and one grouped material-fix pass.

**Goal:** Rebuild source dependencies and nested deployments from current declared inputs.
**Architecture:** Explicit nested codec mode and metadata/resource extractor; graph DAG
orchestrator using existing pinned compiler/transform pipeline; per-level identity reports.
**Tech Stack:** Python3.11 standard library, project-supplied historical JVM tools.
**Spec:** docs/superpowers/specs/2026-12-13-jvm-deployment-graph-design.md

## Global Constraints
- Existing single-JAR schema1/2 unchanged; graph separate via [jvm] graph.
- Maximum64 nodes/depth8, classic archives64MiB each and recursive extraction128MiB aggregate.
- No original application class/nested archive resource fallback; explicit supplied ownership only.
- Exact member/archive identity, current receipts, runtime/source coverage remain separate claims.

## Review Focus
- Missing/cyclic/unused nodes and transitive classpaths must not hide stale dependencies (Task2).
- Malformed declarations still protect all graph/module/vendor inputs before journal/cleanup (Task2).
- Nested bytes cannot enter resource fallbacks or bypass class/member ownership (Task1/2).
- Failed later nodes invalidate acceptance, while prior output cannot become a new dependency (Task2).
- Aggregate recursion bounds, encoded/member identity and generated ownership remain accurate (Task1/3).

### Task 1: Nested codec and extraction
**Files:** jvm_archive.py, jvm_deploy_archive.py, tests/test_deploy_archive.py.
**Interfaces:** read/_encode(...,nested=False) preserve default behavior;
extract_tree(data,destination,kind)->graph template; compose_node(layout,resources,members)->bytes.
- [x] Write failing tests for WAR/EAR literal roundtrip, explicit member/resource closure,
  class/archive exclusion from resources, bounded recursive metadata-only extraction.
- [x] Observe RED; implement explicit nested mode/extractor; run GREEN and commit.

### Task 2: Source dependency graph and build
**Files:** jvm_graph.py, jvm_project.py, jvm.py; tests/test_graph.py.
**Interfaces:** graph.build(cfg,exact=False,accept=False)->receipt; module.build adds
  dependencies=() file pins for fresh graph artifacts, with provenance separately in graph.
- [x] Write failing DAG/cycle/missing/compile-only/input-protection/failure tests and CLI cases.
- [x] Implement preflight/snapshots, stable attempt dirs, dependency compilation, explicit
  artifact/member producers, generated-class provenance and per-level byte checks.
- [x] Run synthetic normal/-O suites; expect GREEN; commit.

### Task 3: Native qualification and contribution
**Files:** test_graph_native.py, graph docs/examples, profile/catalog/skill notes.
- [x] Owned native two-module WAR/EAR: exact repeats, dependency classpath/inlining edit,
  selected classes and whole nested artifacts, wrong member bytes, failure/stale receipts.
- [x] Document graph roles, ownership templates, supplied dependencies and unproven claims.
- [x] Run native and existing profile regression checks, repocheck and whitespace checks.
- [x] One fresh read-only review; fix material findings RED→GREEN in one pass.
- [x] Push draft PR; verify tested head and CI; leave unmerged.
