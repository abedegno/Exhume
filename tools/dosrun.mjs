// Run batch lines headless in DOS and copy named outputs back. Every compile, assemble,
// library and link step in Exhume goes through this. The DOS is the one tools/dosbackend.mjs
// picks (EXHUME_DOS, or exhume.toml's [toolchain] dos: emu2, dosbox-x, staging, jsdos, or
// auto); with emu2 a line must be a program with an optional redirection, or echo.
//
//   node tools/dosrun.mjs OUTDIR [options]
//     --stage PATH        copy into C:\ before the run: a directory's contents, or one file
//                         (repeatable; the toolchain directories from exhume.toml go here)
//     -f PATH[=DOSNAME]   stage a file in C:\ (DOSNAME defaults to the upper-cased basename);
//                         a directory stages its whole tree under its own name (or DOSNAME)
//     -c "LINE"           a batch line to run, in order (repeatable)
//     -o NAME             an output to copy back to OUTDIR (repeatable; DOS path relative to C:\)
//     -O NAME             an optional output: copied back when it exists, checked when copied,
//                         and its absence is not a failure (an object a failed compile never wrote)
//     -t SECONDS          give up on a run after this long (default 300)
//     --retries N         attempts when the run does not finish or an output is damaged (default 3)
//
// Staged files keep their modification times, so the time stamps a compiler records for a
// source and its headers (Turbo C's dependency records) are the files' own, the same in every
// run, not the moment of staging.
//
// The run's own log is RUN.LOG: each line's output is appended there unless the line
// redirects itself. It is always copied back. An output that is missing (-o only), empty,
// or (for .OBJ) not a well-formed OMF record chain, or (for .EXE) shorter than its MZ header
// says, counts as damaged: it is not copied back, and the whole run is retried. The emulator
// occasionally hands back such files, more often with several emulators running at once
// (js-dos far more than the native ones).
import { runStage } from "./dosbackend.mjs";
import { cpSync, mkdtempSync, mkdirSync, rmSync, writeFileSync, statSync, readdirSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, basename, dirname } from "node:path";

const argv = process.argv.slice(2);
const outDir = argv.shift();
if (!outDir || outDir.startsWith("-")) {
  console.error("usage: node dosrun.mjs OUTDIR [--stage path] [-f path[=NAME]] [-c line] [-o name] [-O name] [-t s]");
  process.exit(2);
}
const stages = [], files = [], lines = [], outs = [], optional = [];
let timeout = 300, retries = 3;
while (argv.length) {
  const a = argv.shift();
  if (a === "--stage") stages.push(argv.shift());
  else if (a === "-f") files.push(argv.shift());
  else if (a === "-c") lines.push(argv.shift());
  else if (a === "-o") outs.push(argv.shift());
  else if (a === "-O") optional.push(argv.shift());
  else if (a === "-t") timeout = Number(argv.shift());
  else if (a === "--retries") retries = Number(argv.shift());
  else { console.error("unknown argument " + a); process.exit(2); }
}

// a chain of OMF records (type, 16-bit length, body) whose bytes each sum to zero (the
// checksum byte Borland writes), ending in MODEND
function omfOk(b) {
  let p = 0;
  while (p + 3 <= b.length) {
    const t = b[p], n = b[p + 1] | (b[p + 2] << 8);
    if (t === 0 || n === 0 || p + 3 + n > b.length) return false;
    let sum = 0;
    for (let i = p; i < p + 3 + n; i++) sum = (sum + b[i]) & 0xff;
    if (sum !== 0) return false;
    p += 3 + n;
    if (t === 0x8a || t === 0x8b) return p <= b.length;
  }
  return false;
}
function exeOk(b) {
  if (b.length < 0x1c || b[0] !== 0x4d || b[1] !== 0x5a) return false;
  const last = b[2] | (b[3] << 8), pages = b[4] | (b[5] << 8);
  const size = last ? (pages - 1) * 512 + last : pages * 512;
  return b.length >= size;
}
function damaged(name, b) {
  if (!b || b.length === 0) return true;
  if (/\.OBJ$/i.test(name)) return !omfOk(b);
  if (/\.EXE$/i.test(name)) return !exeOk(b);
  return false;
}

const stage = mkdtempSync(join(tmpdir(), "exhume-dos-"));
for (const s of stages) {
  if (statSync(s).isDirectory()) {
    for (const e of readdirSync(s)) cpSync(join(s, e), join(stage, e), { recursive: true, preserveTimestamps: true });
  } else cpSync(s, join(stage, basename(s).toUpperCase()), { preserveTimestamps: true });
}
for (const f of files) {
  const eq = f.lastIndexOf("=");
  const src = eq > 0 ? f.slice(0, eq) : f;
  const name = eq > 0 ? f.slice(eq + 1) : basename(src).toUpperCase();
  const dst = join(stage, name);
  mkdirSync(dirname(dst), { recursive: true });
  cpSync(src, dst, { recursive: statSync(src).isDirectory(), preserveTimestamps: true });
}
writeFileSync(join(stage, "RUN.BAT"), [
  "@echo off",
  ...lines.map(l => /[<>|]/.test(l) || /^(cd|copy|del|echo|if|rem|set|md|type)\b/i.test(l) ? l : `${l} >> RUN.LOG`),
  "echo DONE > DONE.TXT", ""].join("\r\n"));

let ok = false;
for (let attempt = 0; attempt < retries && !ok; attempt++) {
  if (attempt) console.log("run did not finish or left a damaged output, retrying");
  let bad = false;
  try {
    const run = await runStage(stage, "RUN.BAT", timeout);
    try {
      if (!run.finished) { bad = true; console.log("timed out"); }
      mkdirSync(outDir, { recursive: true });
      for (const n of [...outs, ...optional, "RUN.LOG"]) {
        const b = await run.read(n);
        const opt = optional.includes(n) || n === "RUN.LOG";
        const dmg = n !== "RUN.LOG" && damaged(n, b);
        if ((b || !opt) && dmg) { bad = true; console.log("missing or damaged", n); }
        // a damaged output is never copied back, where a tool would take it for a good one
        if (b && !dmg) writeFileSync(join(outDir, basename(n.replace(/\\/g, "/"))), b);
      }
    } finally { await run.close(); }
  } catch (e) {
    bad = true; console.log("error", e.message);
    if (/^emu2 backend:|^EXHUME_DOS=/.test(e.message)) break;     // retrying cannot help
  }
  ok = !bad;
}
rmSync(stage, { recursive: true, force: true });
console.log(ok ? "done" : "failed");
process.exit(ok ? 0 : 1);
