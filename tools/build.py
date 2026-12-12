"""Compile or assemble sources in headless DOS into <build>/<STEM>/<STEM>.OBJ.

    python3 tools/build.py SRC [SRC ...] [--jobs N] [--batch K]
    python3 tools/build.py --all [--jobs N] [--batch K]      every source with a target line
                                                              or a /* fardata */ line

Each source's switches come from its `/* opts: ... */` line (else the config's defaults);
the command lines from the toolchain profile. Several sources share one DOS session (K per
session, default 1; --all defaults to 12; a source that fails in a batch is built once more
in a session of its own) and N sessions run at once. N defaults to what
tools/dosbatch.py's sessions() says for the DOS in use (tools/dosbackend.mjs): one per core up
to 12 in emu2 or DOSBox, 3 in js-dos, where more emulators at once slow each other and make
the emulator's damaged outputs more frequent; EXHUME_DOS_SESSIONS or [toolchain] sessions
override it.

The project's shared headers ([project] include, default src/include), and the runtime's
(runtime/include: portable.h, unless the project has a header of that name), are copied into
C:\\ beside the sources for every session, where `#include "name.h"` finds them; a header with
the name of a file the toolchain stages stops the build, since it would replace that file.
Sources are found in every directory under src (tools/sources.py).

With [toolchain] native = "bcc20" on the Borland C++ 2.0 profile, C sources compile in-process
instead (below); --jobs then also caps those compiles at once.

The old object is deleted before a build, so a failed compile never leaves a stale object
behind for match or verify to read. Each source's log is <build>/<STEM>/BUILD.LOG.
Exit status 1 if any source failed."""
import os, sys, re, subprocess, tempfile, shutil, glob
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
here = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, here)
import config, sources, compile_context


def log_problems(cfg, text):
    """(problem lines, fatal?) in a build log, by the profile's patterns."""
    lg = cfg.profile.get('log', {})
    msgs = [l for l in text.splitlines() if re.search(lg.get('problem', 'Error'), l)
            and not (lg.get('benign') and re.search(lg['benign'], l))]
    return msgs, any(re.search(lg.get('fatal', 'Error|Fatal'), l) for l in msgs)


def shared_headers(cfg, stage=None):
    """[(path, DOS name)] of the include directories' headers (the project's, then the
    runtime's, a name staged once), checked against the names the toolchain stages."""
    staged = set()
    for s in (cfg.stage if stage is None else stage):
        if os.path.isdir(s): staged.update(n.upper() for n in os.listdir(s))
        else: staged.add(os.path.basename(s).upper())
    out, have = [], set()
    for d in cfg.includes:
        if not os.path.isdir(d): continue
        for n in sorted(os.listdir(d)):
            if not n.lower().endswith(('.h', '.inc', '.ash', '.equ')) or n.upper() in have: continue
            if n.upper() in staged:
                sys.exit(f'{os.path.join(d, n)} has the name of a file the toolchain stages; rename it')
            out.append((os.path.join(d, n), n.upper())); have.add(n.upper())
    return out


def staged_text(cfg, path, tmp, name):
    """path, or, when the profile's [stage] crlf is set, a copy in tmp with CRLF line ends
    (Turbo C 2.0 misreads a source or header whose lines end in a bare LF:
    profiles/borland-tc20/compiler.md). The copy keeps the file's modification time, which
    the compiler records."""
    if not cfg.profile.get('stage', {}).get('crlf'): return path
    raw = Path(path).read_bytes()
    fixed = re.sub(rb'\r?\n', b'\r\n', raw)
    if fixed == raw: return path
    out = os.path.join(tmp, 'crlf-' + name)
    Path(out).write_bytes(fixed)
    shutil.copystat(path, out)
    return out


def publish_object(path, raw):
    """Expose only a completely written object; clean up an interrupted write."""
    descriptor, temporary = tempfile.mkstemp(prefix='.object-', suffix='.tmp',
                                             dir=os.path.dirname(path))
    try:
        with os.fdopen(descriptor, 'wb') as stream:
            stream.write(raw)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def _session(cfg, srcs, timeout):
    """One DOS session building srcs. Returns {stem: log text}; objects land in place."""
    tmp = tempfile.mkdtemp(prefix='exhume-build-')
    cmd = ['node', os.path.join(here, 'dosrun.mjs'), tmp, '-t', str(timeout)]
    which = getattr(cfg, 'compiler', lambda src: None)
    compiler = which(srcs[0]) if srcs else None
    if any(which(src) != compiler for src in srcs):
        raise ValueError('one DOS session builds sources of one compiler only')
    stage = cfg.compilers[compiler]['stage'] if compiler else cfg.stage
    for s in stage: cmd += ['--stage', s]
    for h, name in shared_headers(cfg, stage): cmd += ['-f', f'{staged_text(cfg, h, tmp, name)}={name}']
    stems = []
    source_paths = {}
    for src in srcs:
        stem = cfg.stem(src); ext = os.path.splitext(src)[1].upper(); stems.append(stem)
        source_paths[stem] = src
        obj = cfg.obj(stem)
        if os.path.exists(obj): os.remove(obj)
        composed = compile_context.compose_source(src, cfg) if ext == '.C' else None
        staged_source = src
        if composed is not None:
            staged_source = os.path.join(tmp, 'context-' + stem + '.C')
            with open(staged_source, 'w', encoding='latin1') as stream:
                stream.write(composed)
        staged_source = staged_text(cfg, staged_source, tmp, stem + ext)
        _, opts = cfg.directives(src)
        kind = 'asm' if ext == '.ASM' else 'c'
        command = cfg.compilers[compiler]['c_command'] if compiler and kind == 'c' else cfg.command(kind)
        line = command.format(opts=opts, file=stem + ext)
        cmd += ['-f', f'{staged_source}={stem}{ext}', '-c', f'{line} > {stem}.LOG', '-O', stem + '.OBJ', '-O', stem + '.LOG']
    r = subprocess.run(cmd, capture_output=True, text=True)
    logs = {}
    for stem in stems:
        out = os.path.join(cfg.build, stem); os.makedirs(out, exist_ok=True)
        lp = os.path.join(tmp, stem + '.LOG')
        logs[stem] = Path(lp).read_text(encoding='latin1') if os.path.exists(lp) else ''
        if r.returncode: logs[stem] += '\nexhume: the DOS run failed: ' + r.stdout.strip().replace('\n', '; ')
        compiled = os.path.join(tmp, stem + '.OBJ')
        if os.path.exists(compiled):
            try:
                with open(compiled, 'rb') as stream:
                    raw = stream.read()
                raw = compile_context.finish_object(source_paths[stem], cfg, raw,
                                                    os.path.join(out, 'CONTEXT'))
                publish_object(os.path.join(out, stem + '.OBJ'), raw)
            except (ValueError, OSError, RuntimeError) as error:
                logs[stem] += '\nFatal: compilation context: ' + str(error) + '\n'
        with open(os.path.join(out, 'BUILD.LOG'), 'w', encoding='latin1') as stream:
            stream.write(logs[stem])
    shutil.rmtree(tmp, ignore_errors=True)
    return logs


# ---- in-process compiles (the bcc20 port's compile servers) ----
# With [toolchain] native = "bcc20" (or EXHUME_NATIVE=bcc20) on the Borland C++ 2.0 profile,
# C sources of the default compiler are compiled by the bcc20 port (tools/bcc20.py's Pool of
# bcc20run --serve processes) instead of in DOS: the same command line, C:\ staged the same way
# (each stage directory's contents, then the shared headers, kept in every server, and the
# source), the object and the console text back from memory.  No more than native_workers
# compiles run at once ([toolchain] native_workers, EXHUME_NATIVE_WORKERS or --jobs; default
# one fewer than the cores), at native_nice priority.  A compile that has BCC run TASM (-B,
# inline assembly) stays in-process when an emu2 is at hand (EXHUME_EMU2, or tools/emu2/emu2):
# the port runs TASM in it on the job's files (BCC_DOS_RUNNER); without one it goes to DOS.

last_in_process = 0             # how many of the last build()'s sources compiled in-process


def native_wanted(cfg, src):
    return (cfg.native == 'bcc20' and cfg.profile_name == 'borland-bc20'
            and src.upper().endswith('.C') and getattr(cfg, 'compiler', lambda s: None)(src) is None)


def _native_root(cfg):
    r"""a directory standing for C:\ as a DOS session stages it: each stage directory's
    contents (a later one wins), or the file itself"""
    root = tempfile.mkdtemp(prefix='exhume-native-')
    for s in cfg.stage:
        entries = [(os.path.join(s, e), e) for e in os.listdir(s)] if os.path.isdir(s) \
            else [(s, os.path.basename(s).upper())]
        for path, name in entries:
            link = os.path.join(root, name)
            if os.path.lexists(link): os.remove(link)
            os.symlink(os.path.abspath(path), link)
    return root


def _dos_runner():
    """an emu2 for the port to run TASM in (-B), or None"""
    for p in (os.environ.get('EXHUME_EMU2'), os.path.join(here, 'emu2', 'emu2')):
        if p and os.path.exists(p):
            return p
    return None


def build_native(cfg, srcs, workers=None, timeout=300):
    """Compile srcs in-process; returns ({stem: (ok, problem lines)}, sources left for DOS)."""
    import shlex
    import bcc20
    runner = _dos_runner()
    if runner and not os.environ.get('BCC_DOS_RUNNER'):
        os.environ['BCC_DOS_RUNNER'] = runner       # the compile servers inherit it
    root = _native_root(cfg)
    work = []
    for src in srcs:
        stem = cfg.stem(src)
        obj = cfg.obj(stem)
        if os.path.exists(obj): os.remove(obj)
        composed = compile_context.compose_source(src, cfg)
        text = composed.encode('latin1') if composed is not None else Path(src).read_bytes()
        _, opts = cfg.directives(src)
        line = cfg.profile['c']['command'].format(opts=opts, file=stem + '.C')
        work.append((src, stem, shlex.split(line.replace('\\', '\\\\'))[1:], {stem + '.C': text}))
    res, to_dos = {}, []
    workers = workers or cfg.native_workers or bcc20.default_workers()
    try:
        with bcc20.Pool(workers=min(workers, max(1, len(work))), root=root,
                        nice=cfg.native_nice, timeout=timeout) as pool:
            pool.keep({name: Path(h).read_bytes() for h, name in shared_headers(cfg)})
            results = pool.map([(args, files) for _, _, args, files in work])
        for (src, stem, _, _), r in zip(work, results):
            if 'Unable to execute command' in r.console:
                to_dos.append(src)
                continue
            out = os.path.join(cfg.build, stem); os.makedirs(out, exist_ok=True)
            log = r.console
            raw = r.outputs.get(stem.upper() + '.OBJ')
            if raw is not None:
                try:
                    raw = compile_context.finish_object(src, cfg, raw, os.path.join(out, 'CONTEXT'))
                    publish_object(os.path.join(out, stem + '.OBJ'), raw)
                except (ValueError, OSError, RuntimeError) as error:
                    log += '\nFatal: compilation context: ' + str(error) + '\n'
            with open(os.path.join(out, 'BUILD.LOG'), 'w', encoding='latin1') as stream:
                stream.write(log)
            msgs, fatal = log_problems(cfg, log)
            ok = not fatal and r.status != -2 and os.path.exists(cfg.obj(stem)) and os.path.getsize(cfg.obj(stem)) > 0
            res[stem] = (ok, msgs if msgs or ok else ['no object written'])
    finally:
        shutil.rmtree(root, ignore_errors=True)
    return res, to_dos


def build(cfg, srcs, jobs=None, batch=1, timeout=300, native_jobs=None):
    """Build srcs, jobs sessions at once (default: dosbatch.sessions()); returns {stem: (ok,
    problem lines)}."""
    global last_in_process
    if cfg.object_model == "jvm-classfile":
        raise ValueError("JVM builds use the whole-JAR profile runner in tools/build.py")
    if cfg.object_model == "swf-avm1":
        raise ValueError("Flash8/AVM1 programmatic builds use profile project.build; shared CLI: tools/build.py")
    if cfg.object_model == "omf32-le":
        raise ValueError("Watcom programmatic builds use wproject.build_source; shared CLI: tools/build.py")
    res = {}
    native = [s for s in srcs if native_wanted(cfg, s)]
    last_in_process = 0
    if native:
        res, back = build_native(cfg, native, workers=native_jobs, timeout=timeout)
        last_in_process = len(native) - len(back)
        srcs = [s for s in srcs if s not in native or s in back]
        if not srcs:
            return res
    if jobs is None:
        import dosbatch
        jobs = dosbatch.sessions() if len(srcs) > batch else 1
    by_compiler = {}
    which = getattr(cfg, 'compiler', lambda src: None)
    for src in srcs: by_compiler.setdefault(which(src), []).append(src)
    groups = [g[i:i + batch] for g in by_compiler.values() for i in range(0, len(g), batch)]
    with ThreadPoolExecutor(max(1, jobs)) as pool:
        for logs in pool.map(lambda g: _session(cfg, g, timeout * max(1, len(g) // 4 + 1)), groups):
            for stem, text in logs.items():
                msgs, fatal = log_problems(cfg, text)
                # an object with no log of its own is not trusted: the session died around it
                ok = not fatal and os.path.exists(cfg.obj(stem)) and os.path.getsize(cfg.obj(stem)) > 0 \
                    and bool(text.split('\nexhume: the DOS run failed')[0].strip())
                res[stem] = (ok, msgs if msgs or ok else ['no object written'])
    return res


def all_sources(cfg):
    """Every source with a target line or a /* fardata */ line, in every directory under src."""
    out = []
    for p in sources.all_sources(cfg):
        text = open(p, encoding='latin1').read(4000)
        if re.search(r'/\*\s*(target:\s*\w+|fardata)\s*\*/', text): out.append(p)
    return out


def main(argv):
    path, a = config.pop_config(argv)
    cfg = config.load(path)
    if cfg.object_model == 'jvm-classfile':
        sys.path.insert(0, os.path.join(cfg.profile_dir, 'tools'))
        import importlib
        return importlib.import_module('jvm').main(cfg, a, 'build')
    if cfg.object_model == 'swf-avm1':
        sys.path.insert(0, os.path.join(cfg.profile_dir, 'tools'))
        import importlib
        return importlib.import_module('flash').main(cfg, a, 'build')
    if cfg.object_model == 'omf32-le':
        sys.path.insert(0, os.path.join(cfg.profile_dir, 'tools'))
        import importlib
        return importlib.import_module('wbuild').main(cfg, a)
    def opt(name, default):
        return int(a[a.index(name) + 1]) if name in a else default
    jobs = opt('--jobs', None)
    srcs = all_sources(cfg) if '--all' in a else [x for i, x in enumerate(a) if not x.startswith('--') and (i == 0 or a[i - 1] not in ('--jobs', '--batch'))]
    if not srcs: sys.exit(__doc__)
    batch = opt('--batch', 12 if '--all' in a else 1)
    import dosbatch
    if len(srcs) > 1:
        print(f'{len(srcs)} sources in {dosbatch.backend()}, {jobs or dosbatch.sessions()} sessions at once, {batch} to a session')
    # a source that fails in a batch is built once more alone (a session can die part way)
    res = dosbatch.compile_many(cfg, [os.path.abspath(s) for s in srcs], batch, jobs, native_jobs=jobs)
    bad = 0
    for stem, (ok, msgs) in sorted(res.items()):
        for m in msgs: print(f'{stem}: {m}')
        if not ok: bad += 1; print(f'{stem}: FAILED')
    print(f'-- {len(res) - bad}/{len(res)} built into {cfg.build}')
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
