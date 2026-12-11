# Matching Brief: Turbo Pascal (`turbo-pascal`)

Concise operating rules for agents matching Turbo Pascal units under Exhume.

## Ground rules

1. **One file per original unit:** `src/<UNIT>.PAS`, with `unit <UNIT>;`, routines defined in exact
   original address order, and every top-level routine declared in `interface` so `TPC /GP` emits
   its `.MAP` symbol.
2. **Stubs:** Any routine not yet decompiled must start its implementation header line with
   `{@stub}` (and an empty `begin end;` body). Give it the right parameter signature whenever a
   caller passes arguments to it, and record that signature in `re/symbols.toml`.
3. **Never decompile RTL units:** `System`, `Crt`, `Dos`, `Overlay` (and `Graph`/`Printer`) come
   from the pinned `TURBO.TPL`.
4. **Trust the matcher, not intuition:** A routine counts as matched only when
   `python3 tools/match.py <UNIT> -v` reports `MATCH` (zero opcode, constant, global, call,
   literal-pool, and nested-routine diffs under two-pass layout padding).

## Loop for one routine

1. Inspect the target assembly:
   ```sh
   python3 tools/match.py --dis <UNIT>:<ROUTINE>
   ```
2. Write idiomatic Turbo Pascal in `src/<UNIT>.PAS` (replacing the `{@stub}` marker on that
   routine). Use `dsXXXX` names (or named entries in `re/dseg.toml`) for globals.
3. Run the two-pass matcher:
   ```sh
   python3 tools/match.py <UNIT> --routine <ROUTINE> -v
   ```
4. Read each diff tag:
   - `[length]` / `[opcode]`: statement shape, signed vs. unsigned type (`Integer` vs `Word`,
     `ShortInt` vs `Byte`), loop construct (`for`/`while`/`repeat`), or compiler switch (`{$G+}`, `{$R-}`, `{$B-}`).
   - `[const]`: an immediate did not move under Pass B and differs from the original constant.
   - `[global]`: a moving DS offset resolved to a different `dseg.toml` / `dsXXXX` address.
   - `[call]`: near or far call resolved to a different routine name or wrong stub signature.
   - `[pool]`: pre-entry string/set constant or nested procedure differs.
5. Once every routine in the unit reports `MATCH` (and no `{@stub}` remains), accept the unit:
   ```sh
   python3 tools/merge.py <UNIT>
   ```
6. Run the project gate before pushing (use `--jobs N` to verify units in parallel, or
   `tools/gate.py exact --dgroup-diff` to inspect DGROUP layout drift on a full rebuild):
   ```sh
   python3 tools/gate.py check --jobs 4 --fail-test
   ```
7. Use `profiles/turbo-pascal/tools/tpdonor.py` to match units/routines against reference Pascal
   trees, and `profiles/turbo-pascal/tools/tprename.py audit|apply` to replace placeholder names
   safely without breaking CP437 bytes, line endings, inline `asm`, or TP7's 127-char line limit.

## Field-tested recovery and porting notes

See [recovery-notes.md](recovery-notes.md) before selecting a compiler from a
small probe, linking a BGI driver, or replacing raw offsets with variant records.
Use [porting.md](porting.md) for Free Pascal/Wasm contracts; a modern port build
is a separate validation target and never replaces the original byte-match gate.
