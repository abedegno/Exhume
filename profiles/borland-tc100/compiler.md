# Turbo C++ 1.00, and compilers that were never sold

Learned on the programs in Borland C++ 2.0's box that its own compiler did not build (borland-reborn): TDUMP.EXE, and the Turbo Debugger
family (TD, TPROF, TDINST, TFINST, TDSTRIP, TDRF, TDREMOTE, TFREMOTE, TDCONVRT). All rebuild byte for byte. Only what differs from Turbo
C++ 1.01 is here; the rest is in [../borland-tc101/compiler.md](../borland-tc101/compiler.md). "Control" marks a rule checked with a small test file.

## The tools

| Tool | Size | MD5 |
|---|---|---|
| TCC.EXE 1.00 | 458,560 | `6b152e8602b45ac0a377e56ed2dbcdab` |
| TLINK.EXE 3.0 | 53,414 | `216c8055e62c151e94340495ec33a710` |
| TLIB.EXE | 35,668 | `64ecf1776f4c63004cc5a5b95c016296` |

The start-up module has the same copyright line in 1.00 and 1.01, `Turbo C++ - Copyright 1990 Borland Intl.`, so that line does not tell them apart.

## 1.00 or 1.01?

After a result goes to a register variable, 1.00 uses the copy that is still in AX and 1.01 the variable (control, `-mm -O`, with and without `-Z`):

    int i = f(); use(i);      1.00: mov si,ax / push ax      1.01: mov si,ax / push si

Any function that calls something and passes the result on shows it. The table in
[../borland-bc20/compiler.md](../borland-bc20/compiler.md) compares both with Turbo C 2.01 and Borland C++ 2.0.

TDUMP.EXE matches with 1.00 as it was sold: `TCC -ml -O -Z -N -d -v`, with its own library, start-up module and linker.

## When no released compiler fits

Borland built its tools with whatever compiler it had that week. Suspect the compiler when all of this holds:

- most functions match with one release;
- the rest differ in the same few ways;
- no switch and no way of writing the C removes the difference.

Then compile the same source with every release and see which one has the missing rule. The changed compiler is a copy of the nearest release, made by
the project's build from the user's own TCC.EXE. Never publish it. It is a model: say that the rules are inferred from the program and not
known from Borland.

| Program | Nearest release | What is changed |
|---|---|---|
| Turbo Debugger family | Turbo C++ 1.00 | 1. the high word of a `long` or far pointer is stored first; 2. when equal ends are joined, two variables in the same register are equal; 3. a parameter loses no score when registers are given out |
| IMPLIB, IMPDEF | Borland C++ 2.0 | of two variables with the same score, the last gets SI, as in Turbo C++ 1.01 |
| WRSETUP, WREMOTE | Borland C++ 2.0 | the rule of IMPLIB, and two more |
| TDW | Borland C++ 2.0 | the three of WRSETUP, and four more; one of them rests on a single function |

All three changes of the Turbo Debugger compiler are rules that Borland C++ 2.0 has, so that compiler lies between the two releases.

How to test a changed rule:

- **It must keep everything that already matched.** The second rule was found on one function of TD.EXE after more than a hundred ways of writing it had
  failed; the source from before those attempts then matched unchanged. All other files, and the other programs of the family, still had to match.
- **It should remove oddities, not add them.** The third rule took the keyword `register` out of 3,893 of 3,972 places.
- **Read the compiler.** borland-reborn has Borland C++ 2.0's compiler as commented C. The pass that makes the code in question says what
  the rule depends on, which tells you what to vary.
- **The library can be another compiler's.** In these programs its modules need Turbo C++ 1.00 as sold, and TD's software floating point needs Turbo C 2.01.

## Turbo Link 3.0 and Turbo Debugger's overlays

TD.EXE needs TLINK 3.0. TLINK 3.01 and 4.0 lay the file out in another way. Its overlay stubs hold `INT 0FEh` (`CD FE`) and not `INT 3Fh`, which TLINK's switch
`/o#fe` gives, presumably because the program being debugged may use 3Fh. Exhume looks for 3Fh only, so give it a copy of the program in which the stub
bytes are changed.

## Turbo C 2.01

TD286.EXE's own code has the source of TD.EXE, compiled with Turbo C 2.01 (`-mm -O -Z`). Differences that needed a change in the source:

- It wants CR LF at the end of each line.
- Locals are laid out upwards in the order of their declaration. The later compilers go downwards. To suit both, declare each local in the
  block that uses it.
- An `enum` variable gets no register (control). An `int` that stays in memory while DI is free can be an `enum`.
- `if ((x = f()) != 0)`, `x = f(); if (x)` and `if (x = f(), x)` give three different codes.
- It joins the equal ends of `a ? b : c`. It did not join those of `if` and `else` except for the last statement (control).
- Uninitialised variables are placed by (first letter + 4 * last letter + 32 * length) mod 1024 of the name.
- Assembler parts of its library need TASM 1.01.
