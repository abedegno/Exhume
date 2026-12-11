# golang-modern

This profile is for matching programs built by a recent Go compiler (Go 1.20 and later, tested on Go 1.26) for linux/amd64. Unlike the golang-180 profile, it does not fingerprint a toolchain or drive the compiler itself. A project brings its own build script, and these tools read the reference binary and the candidate binary that the build produces. They tell which functions match, show what differs, and write a skeleton source tree that builds and puts every function on the line where the original has it.

The tools are pure Python and need `objdump` (LLVM or GNU) on the PATH. The tests build a small fixture module, `shop`, with the host's Go, so they need `go` as well. Run them from the repository root.

```
python3 -m unittest discover -s profiles/golang-modern/tests -t .
```

## The tools

### gobin.py

`gobin.py` reads a Go ELF binary: its functions, line tables, inlining trees and build info. It works on stripped and unstripped binaries, linked internally or externally. The other tools import it.

```
gobin.py funcs BINARY
gobin.py lines BINARY NAME
gobin.py inltree BINARY NAME
gobin.py buildinfo BINARY
```

### gocmpx.py

`gocmpx.py` compares functions of two binaries and gives each one of these statuses: MATCH, LINES (same code, a different line table), INLINE (same code and lines, a different inlined call), DIFF, SIZE or MISSING. Calls and jumps that leave the function must reach a function of the same name in both binaries. String literals, type descriptors and itabs are compared by content or name; other references to data are masked.

```
gocmpx.py REF CAND REGEX
gocmpx.py REF CAND --diff NAME
```

What a MATCH vouches for: the instructions are equal apart from the 4-byte displacements of calls, jumps that leave the function and RIP-relative operands; every call or jump that leaves the function reaches the same offset of a function of the same name; and of the RIP-relative (data) operands, those that point at a function or a function value point at the same function, those that point at a type descriptor or an itab name the same types, and those that load the address of a string literal whose length is loaded beside it (in the next argument register, or stored as the second word of a string header in the same block) point at equal bytes. Every other data operand is masked: globals, jump tables, other static data, and strings whose length cannot be paired with the address. A length in the next register is not paired when either register is written later in the block. When the block falls through into the next one, the length is also not paired when that next block, before its first call or jump, changes either register by arithmetic on itself (`add`, `sub`, `inc`, `dec`, or `lea r, [r+k]`), or reads memory through the address register with `movups` or `movdqu`. Go copies a large struct literal with a loop that starts that way, from the address of a static template and a count of 64 byte blocks: the loop advances the address and counts the count down, and that pair is not a string. A plain overwrite of either register in the next block, from another source, keeps the pair. The pair is made at the `lea`, and a later overwrite does not change what the `lea` loaded. This keeps the check for a string that is set in one arm of an `if` and falls into a block that moves it to other argument registers and then sets the first two registers to something else before a call. Arithmetic or a copy after such an overwrite does not count, since the register no longer holds the address. Equal sources never give a DIFF, because a length is only paired in those two forms, and the pairing found in the reference is used at the same offset of the candidate. The command prints to stderr how many data operands of the MATCH functions were compared by content, by type, by function and how many stayed masked; `--diff` prints the same counts for its function, and `gogatex.py` for the functions it scores.

The first form prints one line per function of REF whose name matches REGEX. The second form prints one function of both binaries side by side, after padding is trimmed. Each row shows the offset, the instruction with call targets and function addresses as names, the source file and line, and the innermost inlined callee. A row is marked `*` when the instructions differ and `~` when only the line or the inlined callee differs. The two sides are aligned by a sequence diff, so the listing also works when the sizes differ.

### gogatex.py

`gogatex.py` is the gate. It compares every first-party function of a candidate with the reference and keeps a status file with one row per function. A function is first-party when its file starts with the prefix, or when its name starts with a `--name-prefix`. The second rule also selects closures made by inlined library calls and functions that the compiler generates, such as method wrappers.

```
gogatex.py REF CAND STATUS_TSV --prefix shop/ [--exclude /vendor/] [--name-prefix shop/]
           [--src DIR] [--only REGEX] [--accept-regressions]
           [--accept-regressions-from NAME]...
```

The last line reads `matched N of M; fitted F; waiting W; K of the matched call unmatched code`. N counts the rows that are MATCH and M all rows. F counts the functions whose source holds a `// fitted:` comment. W counts the functions marked as waiting (see below) that are not MATCH. K counts the MATCH rows whose `waits` is not empty. When a function that matched before no longer matches, the gate prints `REGRESSED` and its name, exits with status 1 and leaves the status file as it was. The regression is reported again on every run until it is fixed, or until it is recorded with `--accept-regressions`. A row that matched before and is missing from the new result for any reason (gone from the reference, no longer selected) counts as a regression too. `--accept-regressions-from NAME` accepts a narrower set: a regressed row whose `waits` in the old file names NAME, when NAME is MATCH in this run (or, under `--only` and not scored, in the file, as long as NAME is still selected in the reference), and whose new status is SIZE, DIFF, LINES or INLINE. A callee's body can change a function's code, but it cannot make the function MISSING or DUP, so those stay regressions. Such a row prints `ACCEPTED`, its name, `caused by NAME` and its new status, and is written with that status. When another regression is refused, nothing is written, and the line starts with `WOULD-ACCEPT` instead. Use it when NAME has just got its real body and its callers changed through inlining or escape analysis. Any other regression still prints `REGRESSED` and blocks the write, so the file is written, with exit status 0, only when every regression is accepted. The option can be given more than once. A selection that yields no function at all, for example a wrong `--prefix`, is a tool error (exit 2) and the file is left alone. When a regression blocks the write, the last line gives the totals of the unchanged file and says so. With `--only REGEX`, only the functions whose names match are scored, and the other rows of the status file are kept. A first run with `--only`, when there is no status file yet, produces a file that holds only the scored rows.

The status file has the columns `name`, `file`, `status`, `fitted`, `since` and `waits`. A file of the first five columns, written by an older gate, is read with empty `waits`. The `waits` column names the functions that this function calls, jumps to or takes the address of in the reference's code, and that are either first-party and not MATCH in this run, or absent from the candidate. When such a function gets its real body, the caller can change through inlining or escape analysis, so a MATCH with a non-empty `waits` may not last. Only the function's own instructions are read: a call made inside an inlined callee counts when its call instruction is in the function. The names are sorted and separated by single spaces. A Go symbol name can hold commas, semicolons and spaces (a generic instantiation over a struct type), so no separator is safe on its own: in each name `%` is written as `%25` and a space as `%20`. With `--src`, `waits` also names the functions that the reference always inlines and that are still stubs. Such a function has no entry in the function table and so no row of its own, but the inlining tree of each function it was inlined into names it, with its file and start line. The gate adds it to the caller's `waits` when it is first-party by the same rules as above (its file, or its name) and its declaration line in the source tree still ends in the `// skel:stub` marker that `goskel.py` writes, with or without words after it such as `inline-only`. The reference can also inline a function into one caller and keep it as a function of its own for the others. Such a function has a row, and there is no call to it in the caller that inlined it. The gate adds it to that caller's `waits` while its line is still a stub or while its row is not MATCH in this run, so a caller marked as waiting is not sent back with `RESCORE` before the callee matches. Without `--src`, only called functions are listed.

The `waits` lists are recomputed for every row on every run that writes the status file, including runs with `--only`. A row that was not scored in the run gets its list from the reference's calls and inlining tree and the statuses of the run, without being compared again, so a list never names a function that has matched since. A row that `--only` keeps for a function that is no longer selected keeps its old list, because the reference no longer has its code. A row with the status DUP has an empty list.

#### The waiting marker

A function can carry the comment `// waits:` on the line directly above its declaration, or as a trailing comment on the declaration line. Anything after the colon is ignored, so it can hold a note. The marker says that the body is believed to be right, and that it cannot match until the functions it calls are written. The gate reads it from the source tree given with `--src`, for every selected function, whether scored in the run or not. When two functions start on the same line, only the first of them gets the marker, as with `// fitted:`.

The marker adds two kinds of line to the output, which come after the `duplicate names` line and before the `scored` line.

- `RESCORE<TAB>name` is printed for a marked function that is not MATCH and whose `waits` is empty. As far as the gate can tell, every function it calls or inlines now matches, so nothing is left to wait for, and the function should be given to a person or an agent again.
- `WAIT-DONE<TAB>name` is printed for a marked function that is MATCH. The marker can then be deleted.

Both are worked out over the status file as it stands, like the totals, so when a regression blocks the write they use the old file. A marked function counts as matched only when it is MATCH, and the marker changes nothing about the regression rules.

The gate also checks the data operands that the comparator masks, which are mostly package variables. Over all the functions scored MATCH in the run, it pairs each masked operand's address in the reference with its address in the candidate, at the same instruction. A reference address should always pair with one candidate address, and the reverse. Pairings that break this are grouped into conflicts. A conflict is decided when the pairing used by the most functions has at least ten times as many functions as every other pairing in it. In a decided conflict, every operand of the other pairings is printed as `GLOBAL<TAB>name<TAB>+OFF: PAIRING, but MAJORITY`, where each pairing reads `REF -> CAND (N operands in M functions)`. These functions are the likely culprits. One line, `GLOBAL-BYSTANDERS<TAB>N functions share the other pairing, first NAME+OFF`, sums up the majority. When the counts are closer than that, the majority can just as well be the wrong side, so the gate names no culprit. Every operand of the conflict is printed as `GLOBAL<TAB>name<TAB>+OFF: PAIRING conflicts with OTHER`, where OTHER is the largest other pairing, and there is no bystanders line. Both pairings and their counts are on each line, so the reader can judge which side is wrong. A function that names the wrong variable of the right size shows up here, and so does a variable whose type has the wrong size, such as an empty struct in the candidate, which shares its address with other empty variables. These lines are warnings: they change no status and no exit status. The line `globals: K functions likely wrong, B bystanders, U undecided in G conflicts; C content mismatches, S operands skipped (D distinct addresses; R runtime); N confirmed through init` comes before the last line. K counts the likely culprits of decided conflicts, B the functions of their majorities that are not culprits elsewhere, U the functions of undecided conflicts that are not culprits elsewhere, and G all conflicts. The fields after the semicolon are explained in the next section. Under `--only` it ends with `(partial run: unscored functions not checked)`. Read-only data is checked too: the linker merges objects there by content in the same way in both binaries, so equal sources still pair one to one.

#### What the globals hold

The check above needs two functions that use the same address. A single function that returns the wrong package variable still matches on its own, because the comparator masks the address. So the gate also reads what each masked variable holds in each binary and compares that. It does this for every function scored in the run whose code is equal (MATCH, LINES or INLINE). The binary does not say what type a variable has, so the tool decides from the words stored at the address, in each binary on its own.

These are compared:

- A string, which is a pointer into read-only data followed by a length that fits there, is compared by its bytes.
- An interface value, which is a type descriptor or an itab followed by a data pointer, is compared by the name of its type. Go lays out a package variable set to `errors.New("...")` this way, with no init code. When the object it points to begins with a string, that string is compared too. When the type holds no pointers and is at most 64 bytes, all of the object's bytes are compared instead.
- A function value is compared by the name of the function.
- A pointer to other read-only data is compared by the first eight bytes there, when they are not an address.
- A plain word, such as an integer, a bool or a float, is compared by the bytes the instruction reads.

When the value at one of the two addresses cannot be read in this way, the tool looks at the kind of area each address lies in. There are three kinds: read-only data, initialised writable data, and zero-initialised storage. Equal sources put a variable in the same kind of area in both binaries, so two addresses in different kinds of area are a difference:

- Read-only data against a writable variable, in either direction, is reported as `reference holds read-only data, candidate holds a writable variable`, or the other way round. This is what a source shows when it declares a package-level `var` where the original has a constant or a read-only table, or the reverse.
- Initialised writable data against zero-initialised storage is reported only when the initialised side holds at least one byte that is not zero over the width the instruction reads (eight bytes when the operand is only an address). A variable that is explicitly initialised to zero may be put in either area, so it is skipped. The initialised side is described with what it holds, as in `a writable variable holding int 5`.

Two addresses that both lie in read-only data are compared too. A short string stored into a struct field, a float constant and a constant boxed in an interface value all point there, and the comparator masks them when it finds no string length next to the address. When the first word at the address is itself an address, the tool compares what it points to: a string by its bytes, a type by its name, or eight bytes there that are not an address. Otherwise it compares the bytes the instruction reads, or the first byte when the instruction only takes the address. Equal sources hold equal bytes there. A difference reads like `reference holds read-only data holding bytes 61, candidate holds read-only data holding bytes 62`. Data whose words are addresses into code, such as a jump table, is skipped and counted.

The Go compiler builds a struct literal with more than four constant elements as a static template in read-only data, and the function copies the template into place. A wrong constant inside the template would not show in the first byte, so when the code copies the data that a `lea` points at, the tool learns from the copy how many bytes it reads and compares all of them. These copies are recognised:

- loads through the register at constant offsets, with no loop. The size is the highest offset read plus the width of that load.
- the copy loop of Go 1.26: a count set as an immediate, then a block of loads through the register and stores through another register, an `add` of the block size to both registers, a `dec` of the count and a `jne` back to the start of the block. The size is the count times the block size, plus what the loads after the loop read.
- `rep movsq`, or another `rep movs`, with the address in `rsi` and an immediate count in `rcx`.
- a call of `runtime.memmove` with the address in `rbx` and an immediate length in `rcx`, and a call of `runtime.wbMove` or `runtime.typedmemmove` with the address in `rcx` and the address of a type descriptor in `rax`. The size is then the size of that type.

A call of `runtime.duffcopy` with the address in `rsi`, and any of the copies above whose count or length is not an immediate, are skipped and counted, since the size cannot be decided. A `lea` whose address is not copied in one of these ways is compared as before. The two templates are compared word by word, eight bytes at a time. A word that is an address in both binaries is compared by what it points at: a string by its bytes, when the next word of the template is its length, a type or an itab by its name, a function by its name, and other read-only data by the eight bytes there. A word that is an address in one binary and not in the other is a difference. This is what an explicit `Field: ""` shows against a literal that leaves the field out, since the first stores the address of an empty string where the second leaves a zero word. Any other word is compared as bytes, except that when the copy ends partway through a word that is an address in either binary, that last part is not compared. A template longer than 64 KiB is skipped. Each word that differs is printed on its own line, which names the word, as in `GLOBAL-CONTENT<TAB>name<TAB>+OFF: template word +0x10: reference holds 0, candidate holds address of ""`. OFF is the offset of the `lea`, and the number after `template word` is the offset of the word in the template.

#### Variables set by init functions

A variable in zero-initialised storage holds nothing to compare in the file. Many such variables are set once in a package's init code, such as a map built at start-up or a compiled regular expression. The tool pairs them through that code. It takes every function whose name ends in `.init` or `.init.N`, where N is a number, that both binaries have, of every package and not only the first-party ones. It decodes and compares each pair. When the code of the two is equal, every instruction that stores to an address at the same offset of both pairs the two addresses as one variable. An address that equal init code pairs with two different addresses is dropped from the map. The map is built once per pair of binaries, from the binaries themselves, so it is complete under `--only` too.

The map is then used for each pair of operand addresses that both lie in zero-initialised storage:

- When the map pairs the two addresses with each other, the operand is confirmed.
- When the map pairs the reference address with a different candidate address, or the candidate address with a different reference address, it is a difference. It is reported as `reference holds the variable set at NAME+0xOFF, candidate holds the variable set at NAME+0xOFF2`, where each place is the store in the init function, or with `another variable` for the side that the map does not know.
- When the map knows neither address, the operand is skipped.

#### What is skipped

These are skipped and counted: a variable in zero-initialised storage that no equal init function sets, an address outside the file, a variable that holds a pointer to another writable variable or to no known area, a plain word whose address is only taken (since its size is then unknown), a variable explicitly initialised to zero against one in zero-initialised storage, read-only data that cannot be read in the way described above on one of the two sides, and a static template whose copy has a length that cannot be decided. An operand that reads the second word of a string or an interface value that another operand of the function already names is not compared twice, and each pair of addresses is compared once per function.

Each difference is printed as `GLOBAL-CONTENT<TAB>name<TAB>+OFF: reference holds X, candidate holds Y`, after the `GLOBAL` lines. X and Y are short descriptions, such as a quoted string cut at 60 bytes, `error "text"`, `int 42`, a type name, `read-only data` or `the variable set at NAME+0xOFF`. When the two binaries hold different kinds of value at the address, such as a string in one and an integer in the other, that is reported too. A line like this means that the source names the wrong variable or declares or initialises it differently. Like the `GLOBAL` lines, these lines change no status, no exit status and nothing written. `gocmpx.py --diff NAME` prints the same lines, without the name, after its instruction rows.

The `globals:` line ends with `; C content mismatches, S operands skipped (D distinct addresses; R runtime); N confirmed through init`. C counts the `GLOBAL-CONTENT` lines and S the skipped operands. In a real program most skipped operands are a few words of the Go runtime that nearly every function touches, such as the write barrier flag, read as `cmp dword ptr [X], 0`, and the base address of zero-size objects, taken with `lea`. So D counts the distinct candidate addresses among the skipped operands, and R counts the skipped operands whose variable belongs to the `runtime` package. R is decided from the candidate's symbol table, by the data symbol that contains the address. When the candidate is stripped, R counts instead the operands whose address a function of the `runtime` package also refers to. That is a little wider, because runtime functions also use some variables of other packages. N counts the operands confirmed through init code.

These still cannot be checked: a variable that the program sets at run time outside init code, for example under a `sync.Once` or on first use; a variable set by an init function whose code differs between the two binaries; and a variable that holds a pointer to writable data, such as a pointer to a struct that the linker laid out statically, since only the pointer would be compared and not what it points to.

### gotypes.py

`gotypes.py` recovers Go type declarations from the runtime type information in a binary. It writes structs with their fields, embedded fields and tags, interfaces with their methods, and other named types. A type that the program never needs at run time is not in the binary.

An instance of a generic type, such as a field of type `*cache.Store[string,int64]`, is written as a placeholder of the same size, because the binary does not hold the generic type's declaration. A caller of the module can give the renderer a test, `generic_ok`, that says whether a generic type is declared in source. When it accepts the type, the instance is written as source, with the type arguments read from the runtime's name of the instance. An argument can be a predeclared type, a named type (whose package is then imported), a pointer, slice, array or map of these, `struct {}`, `interface {}`, or an instance of another accepted generic type. When any argument is something else, such as a function type, or names an unexported type of another package, the placeholder is written as before.

```
gotypes.py BINARY PKG_REGEX
```

### gosig.py

`gosig.py` recovers how many result registers a function has, for functions whose signature is not in the type information. It reads the whole binary and works out, for every function, the registers that must hold a result (read after a direct call before they are written, written before a `ret` and not read again, or passed on by a caller whose results are known) and the registers that may hold one (not garbage at any `ret`). The methods with known types seed both. A function gets an answer only when the two sets agree, it has at least one direct call site, no result is on the stack, and its results are not a mix of integer and floating-point registers. The answer is one class per register, `int` or `float`; how registers group into strings, slices, interfaces or structs stays unknown, so a function that returns a string shows as two `int`.

```
gosig.py BINARY REGEX
```

Each line gives the name, the classes (`-` for no results, `?` for no answer) and the number of direct call sites. It needs `objdump` (LLVM or GNU), as `gocmpx.py` does.

### goskel.py

`goskel.py` writes a skeleton source tree that builds. Every function becomes a one-line stub on the line where it starts in the binary, and the named types of each package go into its `types_recovered.go`. Signatures come from method tables where the linker kept them, and are otherwise guessed: the parameters from the argument layout, the results with `gosig.py`. The file `UNKNOWN.txt` lists every guess.

A function that the compiler inlined at every call has no entry of its own in the function table, but the inlining trees of its callers still name it, with its file and start line. The tool writes a stub for each such function under the prefix, on its start line in its file, and creates the file, or the package, when the tree does not have it. Its signature is unknown, so the stub has no parameters and ends in `// skel:stub inline-only signature unknown`. A method gets its receiver from the name; when the package declares no type of that name, the method is skipped. The instances of a generic function give one stub with as many type parameters as the instances have. `UNKNOWN.txt` lists each of these functions with the number of functions it was inlined into. Every inlined function under the prefix ends with a stub or with one row in `UNKNOWN.txt` that gives the reason. Closures and wrappers are the exception: the compiler makes them from the source of another function, so they are only counted. A function that none of the rules accounts for is listed as `inline-only not written`, so that nothing is dropped without a trace.

A type declared by hand is left out of `types_recovered.go`, but the tool still reads its method table, so the stubs of its methods keep the signatures the binary gives. A generic type declared by hand keeps its type parameters on the receivers of its methods' stubs, for instance `func (*Queue[T1]) Len()`, and the methods that exist only inlined get their stubs as well. A field or a signature whose type is an instance of a generic type that the tree declares by hand is written as source, such as `Orders *Queue[string]`, and the package of each type argument is imported. Without the hand declaration it stays a placeholder of its size, because the tool's own declaration of a generic type is only an empty struct.

```
goskel.py BINARY OUT_DIR --prefix shop/ [--modcache DIR] [--keep TAG] [--adopt-unmarked-stubs]
          [--no-noinline-directives]
```

## Stub markers

The skeleton tool owns only the lines that carry its markers. A stub is one line of the shape below.

```
func Total(items []Item) int { panic("todo") } // skel:stub
```

The rules are these:

- A line that ends in `// skel:stub` or `// skel:import` and is exactly as the tool wrote it belongs to the tool. A later run may replace it, move it or blank it. So does a line that is exactly `//go:noinline // skel:noinline` (see below).
- To claim a function, write its body and remove the marker. The tool then treats the function as hand-written and never stubs it again.
- A marked line that was edited by hand is kept as hand-written, and the tool prints a warning naming it.
- Every other line of a file stays as it was. New stubs and imports go on free lines, which are blank lines outside any declaration, comment or string. A stub whose line is taken goes to the next free line and is listed as moved.
- `types_recovered.go` belongs to the tool and is rewritten on each run. Each declaration in it follows a `// skel:type` line. If the file holds a declaration without that line, the run stops and writes nothing, so that the declaration can be moved to another file first.
- A source file that the tool cannot scan, such as one with a backslash and a newline inside a quoted string, stops the run with a message naming the file, and nothing is written.

## The noinline directive on stubs

A stub is so small that the compiler inlines it into every function that calls it. A caller whose body is already right then compiles to the wrong code, because the inlined panic ends it early, and it cannot match until the callee is written too. When the reference never inlines that callee, its callers in the reference make a real call. The directive `//go:noinline` above the stub makes the candidate's callers make a real call as well.

The tool writes the line `//go:noinline // skel:noinline` directly above a stub when the function has its own entry in the function table and no inlining tree in the binary names it. The compiler reads only the first word after `//go:`, so the marker after it does not change the directive. A stub marked `inline-only` never gets it, and neither does a function that the binary inlines even once, because its callers in the reference inlined it. Generic functions are skipped as well, since their instances are named by shape and the tool cannot tell from the names whether one was inlined. The line goes in only when the line above the stub is blank, is a free line, and holds no code of any function in the binary's line table. Otherwise the stub gets no directive, and `UNKNOWN.txt` lists it with the reason.

A directive line exactly as written belongs to the tool, like a marker line. When a function is claimed, the next run blanks the directive above it, since it belonged to the stub. A comment written by hand in its place is left alone. The directive only ever replaces a blank line, so no other line of a file moves. The option `--no-noinline-directives` writes none and blanks those of earlier runs.

The directive cannot fix every caller. A caller that passes pointers to a stub can still compile differently from the reference, because the compiler's escape analysis reads the stub's body, which panics, and not the real one.

## The keep tag

The linker drops every function that nothing calls, and the functions of a skeleton are mostly not called. With `--keep TAG`, each package also gets a file `zz_keep_<name>.go` that is built only with that tag. It holds one variable whose initialiser names every function and method of the package, so the linker keeps them all and the gate can compare them. A build without the tag is the real program.

Taking a function's address in this way is assumed not to change the function's code. Functions that match the reference while built with the tag support this, because the reference was built without it.

## Limits

- References to data are masked by the comparator. A wrong global of the same size still matches. The gate reports it as `GLOBAL-CONTENT` only when the two variables are statically initialised and hold different values, and as `GLOBAL` only when other functions use the same address. A variable in zero-initialised storage is checked only when equal init code of both binaries sets it, and a variable set at run time outside init code, or one that holds a pointer to writable data, is not checked by content. Static data that happens to look like an address in the same way in both binaries is read as an address.
- Package init functions cannot match under the keep tag. The keep variable is built with `append` so that it is set at run time, and that code goes into the package's init function.
- Only Go 1.26 binaries were tested, and only non-PIE linux/amd64 ELF files. The readers accept Go 1.20 and later, but older layouts have not been checked against real binaries.
