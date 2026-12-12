# Flash 8 / AVM1

A measured **SWF8 FWS/CWS subset**, with a typed passive-asset linker and separate
exact and editable whole-movie builds. This is an AVM1 profile, not a general SWF
implementation, decompiler, renderer, AVM2 verifier or Flash emulator. Flex/AS3 is
not supported. Unknown mixed/executable tags fail explicitly; see [linker.md](linker.md).

The tools generalize recovery work on two native Flash movies: the new linker
reproduced both external project targets literally, with 93 and 42 distinct action
bindings. Those targets, sources and assets remain in their project. Only original
synthetic packet fixtures and a tiny owned ActionScript fixture are tested here.
No application data, compiler, SDK, font or installed Wine prefix is bundled.

## Tools

- `tools/swf8.py`: bounded envelope/tag reader, rejecting unsupported versions,
  compression, truncated lengths and trailing data.
- `tools/assets.py`: extract passive primitives/typed layouts and link complete
  action sections from fresh publisher output, without instruction-stream editing.
- `tools/project.py`: stage current declared inputs, pin external dependencies, run
  a project-owned publisher and invalidate old acceptance on failure.
- `tools/publisher.py` and `publisher.jsfl.in`: a small AS2 timeline publisher for a
  dedicated, normally initialized Flash8/Wine installation. It serializes access and
  restores the registry classpath and prior ASO cache even when compilation fails.
  Larger authoring documents use a project-owned publisher; font bindings and other
  document-specific settings remain that project's responsibility.
- `tools/flash.py`: inspect and migrate a supplied SWF without starting a compiler.

## Project setup

Start with [exhume.toml](examples/exhume.toml) and [flash.json](examples/flash.json).
These contain placeholders, not a bundled working target. Supply your reference,
source, compiler installation and dependency identities. The native publisher
requires an already licensed/initialized dedicated Wine prefix and desktop IPC;
it is not a headless Flash implementation and does not handle activation/installers.

The project manifest declares current `inputs` (files/directories relative to the
project root), pinned `tools`, pinned external `dependencies`, the publisher argv,
its timeout, and the typed `layout`/`assets` paths. The deadline requests publisher
termination; it does not forcibly kill a supervisor during restoration. Cooperative
project publishers must unwind on SIGTERM. The runner waits for cleanup, so a hung
or noncooperative trusted publisher can exceed the deadline and needs operator
attention. The included native publisher handles cancellation, stops and waits for
the dedicated Wine prefix, then restores compiler state before releasing its lock.
The matching `wineserver` beside `wine` must also be declared and pinned.
Symlinks and source/output overlap are rejected. Source hashes describe this attempt, not an immutable recovery baseline.
Tools/dependencies use absolute paths and SHA-256 identities. A dependency directory
may use a nonempty exact `files` mapping; extra files are rejected. Pin the compiler's
SDK/support libraries separately, not just the executable. If a compiler mutates its
cache, the publisher must restore it before the post-build dependency check.

Publisher commands are argument arrays, never shell strings. `{stage}` is a private
copy of declared inputs and `{output}` is a fresh SWF path outside those inputs.
`{tool_NAME}` names a declared pinned tool. The first command element must resolve
to one of those tools. The driver must consume staged source and write the fresh
output, without modifying source/config/dependencies or using a reference payload.
The runner passes a minimal explicit environment; ambient JVM/tool overrides are
not inherited. A publisher script used directly from Exhume should be pinned as a
tool input, along with its imported helpers/template as dependency inputs.

Create passive inputs once, from your supplied target:

```sh
python3 profiles/flash-avm1/tools/flash.py inspect /project/reference/movie.swf
python3 profiles/flash-avm1/tools/flash.py extract /project/reference/movie.swf \
  --assets /project/assets/objects --layout /project/assets/layout.json
```

Extraction writes no original action bytes into either output. Outlines, font hint
data, images and supported passive metadata remain asset data; they are not rebuilt
ActionScript. Migration must be checked against an independently published baseline.

## Shared Exhume commands

```sh
python3 tools/build.py --config /project/exhume.toml --all
python3 tools/match.py --config /project/exhume.toml --all
python3 tools/verify.py --config /project/exhume.toml --all
python3 tools/merge.py --config /project/exhume.toml --all
python3 tools/gate.py --config /project/exhume.toml check
python3 tools/gate.py --config /project/exhume.toml exact
python3 tools/gate.py --config /project/exhume.toml game
```

These operate on the **whole declared movie**, not per-function masked OMF objects.
`build` and `gate game` freshly publish/link editable output. `match`, `verify`,
`merge`, `gate check` and `gate exact` freshly publish/link and compare every final
file byte against the SHA-256-pinned reference. Decompressed equality alone cannot
pass exact acceptance. `merge` records whole-movie acceptance, not Borland symbols.
Unsupported source selectors/OMF flags are rejected rather than falling back to DOS.

Outputs live in `<build>/flash-avm1/`: `movie.swf`, `publisher.log`, `build.json`,
plus `gate.json` after exact success and `accepted.json` after exact merge.
`attempt.json` is authoritative: accept a receipt only when its `attempt` matches
that journal and the journal has a successful status (`PUBLISHED`, `EXACT_FILE`,
or `ACCEPTED`; exact merge requires `ACCEPTED`). `BUILDING` and `FAILED` invalidate
all earlier receipts. The journal and `.lock` are reserved build metadata.

Once preflight identifies and protects every declared input, a new attempt removes
old canonical output/receipts. Failed preflight preserves those files because they
may now be declared inputs, but records `FAILED` with a new attempt ID; their
presence alone never establishes acceptance. Editable builds need no original
source hash updates and deliberately make no exact-file identity claim. Growing
code can promote a short SWF tag envelope to a long envelope without editing code.

**Claims remain separate.** The receipt proves fresh declared publisher output,
unchanged action-section provenance and, in exact mode, literal whole-file identity.
It does **not** prove a trusted project driver's complete first-party source coverage,
vendor attribution, absence of other files it read, or runtime behavior. The publisher
is project-trusted, not sandbox-isolated from the reference/project filesystem.
Establish those properties independently, and test a meaningful edit in the delivered
artifact or live application before calling the result maintainable.

## Tests

```sh
python3 -m unittest discover -s profiles/flash-avm1/tests -t .
```

Packet, mutation, project-runner and dispatch tests need no proprietary tools. Set
`EXHUME_FLASH8_CONFIG` to an external JSON file with `wine`, `prefix`, optional `sdk`
and optional `executable` paths to run the tiny native edit/failure integration test.
The SDK is discovered without assuming a Windows username if exactly one profile
exists. Only the executable in [toolchains.json](toolchains.json) is measured. The
native test compiles two source variants and a deliberate syntax error; it checks
that new bytes reach the SWF. It does not run AVM1 or assert a visual/runtime result.
