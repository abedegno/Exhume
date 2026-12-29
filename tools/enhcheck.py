"""Checks a port's enhancements (runtime/port/sys/enhance.c; Underworld Exhumed's
docs/ENHANCEMENTS.md): each is off by default and carried by the sessions played with it.

    python3 tools/enhcheck.py [--config PATH] selftest      the tools' own handling of format 5
    python3 tools/enhcheck.py [--config PATH] registry      the options, the settings and the
                                                            recordings' enhancements
    python3 tools/enhcheck.py [--config PATH] presentation  each presentation enhancement leaves
                                                            every session's game state as DOS's
    python3 tools/enhcheck.py [--config PATH] coverage      --enhance perspective covers the
                                                            original mappers' pixels exactly
    python3 tools/enhcheck.py [--config PATH] holes         --enhance wide-pitch's back pass fills
                                                            the holes a steep look leaves
    python3 tools/enhcheck.py [--config PATH] looking       --enhance mouse-look and invert-look turn
                                                            and pitch the view by the mouse
    python3 tools/enhcheck.py [--config PATH] keys          --enhance modern-keys and rune-keys: each
                                                            key does its job
    python3 tools/enhcheck.py [--config PATH] baseline check|make|record [NAME ...]
                                                            the port-made goldens of tests/replay/
                                                            enhanced/NAME (timing, gameplay and fixes)
    python3 tools/enhcheck.py [--config PATH] setup check|record [NAME ...]
                                                            the port-made setup sessions of tests/
                                                            replay/setup/NAME, whose scripts use a
                                                            test's cheats (format 6): recorded, and
                                                            checked to replay to the same saved game
    python3 tools/enhcheck.py [--config PATH] all           all of these but baseline make and
                                                            record, setup record, and checks record
    python3 tools/enhcheck.py [--config PATH] checks record  record looking's and keys' scripted
                                                            screens again (tests/replay/checks)

    -j N    replays at once (default: one a core, up to 8, as replay.py verify)

The groups of `all` run side by side, and within a group the replays that do not depend on each
other; at most N replays run at once (each keeps a core busy), while the live runs (registry's
and script's, which wait on the wall clock and use little of a core) run in their group's order
alongside them. script's three screenshot runs, which are judged by the wall clock, each take
one of the N places, ahead of the replays waiting, so that no more than N busy port processes
share the machine while one runs. Each group's results are printed together, in the order above, with its time;
at the end a table gives every group's time, its port runs and their time. The saved game the
enhanced sessions start from (their stage_from session, replayed without enhancements) is made
once a run and shared.

Exit status 0 when every check passes."""
import os, re, sys, json, struct, hashlib, tempfile, shutil, subprocess, threading, time, atexit, traceback
from concurrent.futures import ThreadPoolExecutor
here = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, here)
import replay as R

results = []
JOBS = min(8, os.cpu_count() or 4)


class Slots:
    """JOBS places for busy port processes. A run judged by the wall clock (first=True) takes the
    next free one before any replay waiting, so it waits for one replay at most, not for every
    replay queued (keys queues about sixty)."""
    def __init__(self, n):
        self.free, self.urgent, self.cv = n, 0, threading.Condition()

    def take(self, first=False):
        with self.cv:
            if first: self.urgent += 1
            while self.free == 0 or (not first and self.urgent):
                self.cv.wait()
            if first: self.urgent -= 1
            self.free -= 1

    def give(self):
        with self.cv:
            self.free += 1
            self.cv.notify_all()

    def __enter__(self): self.take()
    def __exit__(self, *a): self.give()


_slots = Slots(JOBS)
_tl = threading.local()             # out: the group's lines, held until it ends; group: its name; planning
_lock = threading.Lock()
STATS = {}                          # group: [port runs, their seconds]


def say(line):
    out = getattr(_tl, 'out', None)
    if out is None: print(line, flush=True)
    else: out.append(line)


def check(name, ok, detail=''):
    if getattr(_tl, 'planning', False): return      # keys' first pass, which only lists its shots
    results.append(bool(ok))
    say(f"{'ok  ' if ok else 'FAIL'} {name}" + (f': {detail}' if detail != '' and not ok else ''))


def _note(dt):
    with _lock:
        s = STATS.setdefault(getattr(_tl, 'group', None) or '-', [0, 0.0])
        s[0] += 1; s[1] += dt


def replay_port(rec, out, extra=(), stage=None, env=None):
    """R.run_port, quiet, waiting for one of the JOBS slots: a replay runs flat out on a core."""
    with _slots:
        t = time.time()
        try:
            return R.run_port(rec, out, list(extra), stage=stage, quiet=True, env=env)
        finally:
            _note(time.time() - t)


def pmap(fn, items, serial=False):
    """[fn(x) for x in items], each in a thread of its own (the replays among them wait for a
    slot), in the items' order; serial: one after another (live runs, whose timing is the wall
    clock's)."""
    items = list(items)
    if serial or len(items) < 2: return [fn(x) for x in items]
    group = getattr(_tl, 'group', None)
    def run(x):
        _tl.group = group
        return fn(x)
    with ThreadPoolExecutor(max_workers=len(items)) as ex:
        return list(ex.map(run, items))


def run_groups(groups):
    """Runs [(name, fn)] side by side, printing each group's lines (and its time) in the list's
    order as soon as it and those before it have ended; then the table of times. An exception
    in a group is a failed check of its own."""
    def run(name, fn):
        _tl.group, _tl.out = name, []
        t = time.time()
        try:
            fn()
        except BaseException:
            check(f'{name}: ran to the end', False, traceback.format_exc()[-1500:])
        return _tl.out, time.time() - t
    t0, took = time.time(), {}
    with ThreadPoolExecutor(max_workers=len(groups)) as ex:
        futs = [(name, ex.submit(run, name, fn)) for name, fn in groups]
        for name, f in futs:
            lines, took[name] = f.result()
            for l in lines: print(l)
            n, s = STATS.get(name, [0, 0.0])
            print(f'-- {name}: {took[name]:.1f} s ({n} port runs, {s:.1f} s of them)', flush=True)
    print(f'enhcheck: times, {JOBS} replays at once (the groups overlap: each its own wall time; its port runs and their time)')
    for name, _ in groups:
        n, s = STATS.get(name, [0, 0.0])
        print(f'  {name:13s} {took[name]:7.1f} s {n:5d} runs {s:7.1f} s')
    tot = sum(v[1] for v in STATS.values())
    print(f'  {"all":13s} {time.time() - t0:7.1f} s {sum(v[0] for v in STATS.values()):5d} runs {tot:7.1f} s', flush=True)


def fake_recording(path, version, names=None):
    """A recording with no runs: the header, and for format 5 the enhancements' chunk."""
    with open(path, 'wb') as f:
        f.write(R.RC.magic + struct.pack('<HHI', version, 0, 0))
        if names is not None:
            b = names.encode()
            f.write(bytes([9]) + struct.pack('<H', len(b)) + b)


def selftest():
    d = tempfile.mkdtemp(prefix='enhcheck-')
    try:
        p4, p5 = os.path.join(d, 'a.rec'), os.path.join(d, 'b.rec')
        fake_recording(p4, 4); fake_recording(p5, 5, 'skip-intro')
        s4, _ = R.read_log(p4); s5, _ = R.read_log(p5)
        check('format 4: no enhancements', s4.get('ENH') is None, s4)
        check('format 5: its enhancements read', s5.get('ENH') == ['skip-intro'], s5)
        ok4, _ = R.dos_can_replay(p4); ok5, why = R.dos_can_replay(p5)
        check('DOS replays format 4', ok4)
        check('DOS refuses format 5, saying why', not ok5 and 'skip-intro' in why, why)
        p6 = os.path.join(d, 'c.rec')
        fake_recording(p6, 6, '')
        with open(p6, 'ab') as f:
            t = b'give 0xA0 20 drop'
            f.write(bytes([10]) + struct.pack('<HI', 4 + len(t), 7) + t)
        s6, _ = R.read_log(p6); ok6, why6 = R.dos_can_replay(p6)
        check('format 6: its cheats read, with their safe points', s6.get('CHEAT') == [(7, 'give 0xA0 20 drop')], s6)
        check('format 6: no enhancements, its chunk empty', s6.get('ENH') == [], s6)
        check('DOS refuses format 6, naming its cheats', not ok6 and 'give 0xA0 20 drop' in why6, why6)
        check('the port replays format 6 with EXHUME_TEST_CHEATS=1 (replay.py sets it)', R.is_cheats(p6) and not R.is_cheats(p5))
        p7, p7c = os.path.join(d, 'd.rec'), os.path.join(d, 'e.rec')
        for p in (p7, p7c):
            fake_recording(p, 7, 'skip-intro')
            with open(p, 'ab') as f:
                t = b'start-level 2\nstart-square 33,5\n'
                f.write(bytes([11]) + struct.pack('<H', len(t)) + t)
        with open(p7c, 'ab') as f:
            t = b'give 0xA0 20 drop'
            f.write(bytes([10]) + struct.pack('<HI', 4 + len(t), 7) + t)
        s7, _ = R.read_log(p7); ok7, why7 = R.dos_can_replay(p7)
        check("format 7: a mod's start read, and its enhancements", s7.get('START') == ['start-level 2', 'start-square 33,5']
              and s7.get('ENH') == ['skip-intro'] and 'CHEAT' not in s7, s7)
        check('DOS refuses format 7, naming the start', not ok7 and 'start-level 2, start-square 33,5' in why7, why7)
        check('format 7 needs EXHUME_TEST_CHEATS=1 only with cheats in it', R.is_cheats(p7c) and not R.is_cheats(p7))
    finally:
        shutil.rmtree(d, ignore_errors=True)
    selftest_presentation()


def selftest_presentation():
    g = [{'ck': [1, 1, 3, 0], 'secs': {'PLYR': 'a', 'VGA': 'x', 'PAL': 'p'}}]
    check('only the screen differs: passes',
          state_diff(g, [{'ck': [1, 1, 3, 0], 'secs': {'PLYR': 'a', 'VGA': 'y', 'PAL': 'q'}}]) == [])
    check('a state section differs: caught',
          state_diff(g, [{'ck': [1, 1, 3, 0], 'secs': {'PLYR': 'b', 'VGA': 'x', 'PAL': 'p'}}]) == [(0, ['PLYR'])])
    check('a missing checkpoint: caught', state_diff(g, []) != [])
    check('a section only one side has: caught',
          state_diff(g, [{'ck': [1, 1, 3, 0], 'secs': {'PLYR': 'a', 'RAND': 'r'}}]) == [(0, ['RAND'])])
    check('the renderer sections are ignored with the screen', SCREEN >= {'VGA', 'PAL', 'CRTC'})
    check('a checkpoint header differs: caught',
          state_diff(g, [{'ck': [1, 1, 4, 0], 'secs': {'PLYR': 'a'}}]) == [(0, ['header'])])


def port(home, *args, hidden=True, exit_after=1500, timed=False, env=None):
    """Runs the port briefly in its own home (offscreen, no sound device), returning (exit
    status, output). hidden=False is a player's run: settings read and written. timed: a run
    judged by the wall clock (a screenshot at a moment), which takes a replay slot (ahead of the
    replays waiting), so that while it runs no more than JOBS busy port processes share the
    machine."""
    extra, env = env or {}, R.port_env()
    env.update(SDL_VIDEODRIVER='dummy', SDL_AUDIODRIVER='dummy')   # dummy: a player's run gets a window
    for k, v in extra.items():          # variables set (None: removed) for this run alone
        if v is None: env.pop(k, None)
        else: env[k] = v
    cmd = [R.port_exe(), R.RC.port_data_flag, R.DATA, R.RC.port_home_flag, home, '--no-recording',
           '--exit-after', str(exit_after)] + (['--hidden'] if hidden else []) + list(args)
    t = time.time()
    if timed: _slots.take(first=True)
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, errors='replace', env=env, timeout=180)
    finally:
        if timed: _slots.give()
    _note(time.time() - t)
    return r.returncode, r.stdout + r.stderr


def settings(home):
    p = os.path.join(home, R.RC.port_name + '.cfg')
    return open(p).read() if os.path.exists(p) else ''


def registry():
    d = tempfile.mkdtemp(prefix='enhcheck-')
    rp = R.RC.port_replay_flag
    try:
        h = os.path.join(d, 'home'); os.makedirs(h)
        rc, out = port(h, '--enhance', 'list')
        check('--enhance list: skip-intro, timing', rc == 0 and 'skip-intro' in out and 'timing' in out, out[-400:])
        rc, out = port(h, '--enhance', 'nope')
        check('an unknown enhancement stops the run, listing the names', rc != 0 and 'skip-intro' in out, out[-400:])
        rc, out = port(h, '--enhance', 'list')
        listed = [l.split()[0] for l in out.splitlines() if l.startswith('  ')]
        # a flag another game has: listed in this game's table with "only", not in --enhance list,
        # and --enhance NAME stops with "NAME is UW2 only"
        others = []
        for name in ('subtitles', 'skill-messages'):
            if name in listed: continue
            rc, out = port(h, '--enhance', name)
            check(f"{name}: another game's, refused as such", rc != 0 and f'{name} is UW2 only' in out, out[-300:])
            others.append(name)
        if R.RC.port_name == 'uw1port':
            check('UW1 lists neither UW2-only flag', others == ['subtitles', 'skill-messages'], (listed, others))
        rc, out = port(h)
        check('none by default: no enhance line', rc == 0 and 'enhance:' not in out, out[-400:])
        rc, out = port(h, '--enhance', 'skip-intro')
        check('--enhance skip-intro: logged, not as DOS', 'enhance: skip-intro (not as DOS)' in out, out[-400:])
        # a fix (enhance.h's ENH_FIX) is listed after the enhancements under a heading of its own,
        # and logged on a line of its own, with no enhance: line when only fixes are on
        fixes = port_flags('fix')
        if fixes:
            rc, out = port(h, '--enhance', 'list')
            check('--enhance list: the fixes after the enhancements, under their own heading',
                  'Fixes for faults of the original' in out and out.index('Fixes for faults') < out.index('  ' + fixes[0] + ' '),
                  out[-600:])
            rc, out = port(h, '--enhance', fixes[0])
            check(f'--enhance {fixes[0]}: logged as a fix, gameplay changed, and no enhance: line',
                  f'fix: {fixes[0]} (not as DOS, gameplay changed)' in out and 'enhance:' not in out, out[-400:])
            rc, out = port(h, '--enhance', 'skip-intro,' + fixes[0])
            check('an enhancement and a fix: a line each',
                  'enhance: skip-intro (not as DOS)' in out and f'fix: {fixes[0]} (not as DOS, gameplay changed)' in out, out[-400:])
        rc, out = port(h, '--enhance', 'skip-intro', hidden=False)
        check("a player's run saves it", 'enhance=skip-intro' in settings(h), settings(h))
        rc, out = port(h, hidden=False)
        check("the next player's run has it", 'enhance: skip-intro' in out, out[-400:])
        rc, out = port(h)
        check('a hidden run ignores the settings file', 'enhance:' not in out, out[-400:])
        rc, out = port(h, '--no-enhance', 'skip-intro', hidden=False)
        check('--no-enhance turns it off and saves that',
              'enhance:' not in out and 'enhance=skip-intro' not in settings(h), settings(h))
        with open(os.path.join(h, R.RC.port_name + '.cfg'), 'a') as f: f.write('enhance=skip-intro,from-the-future\n')
        rc, out = port(h, hidden=False)
        check('an unknown enhancement in the settings: a warning, the game runs',
              rc == 0 and 'from-the-future' in out and 'enhance: skip-intro' in out, out[-400:])
        # a recording carries its enhancements, and a replay restores them
        r = os.path.join(d, 'rec'); os.makedirs(r)
        rec = os.path.join(r, 'RECORD.OUT')
        rc, out = port(r, '--record', '--enhance', 'skip-intro')
        data = open(rec, 'rb').read() if os.path.exists(rec) else b''
        check('a recording with an enhancement is format 5 and names it',
              data[4:5] == b'\x05' and b'skip-intro' in data[:64], (rc, data[:20], out[-300:]))
        s = R.read_log(rec)[0] if data else {}
        check('read_log reads its enhancements', s.get('ENH') == ['skip-intro'], s.get('ENH'))
        h2 = os.path.join(d, 'h2'); os.makedirs(h2)
        kept = os.path.join(d, 'with.rec'); shutil.copy(rec, kept) if data else None
        rc, out = port(h2, rp, kept)
        check('its replay restores them', 'enhance: skip-intro' in out, out[-400:])
        rc, out = port(h2, rp, kept, '--no-enhance', 'skip-intro')
        check('a replay of it refuses --enhance and --no-enhance', rc != 0 and 'recording' in out, out[-400:])
        bad = os.path.join(d, 'bad.rec'); open(bad, 'wb').write(data.replace(b'skip-intro', b'skip-intrx', 1))
        rc, out = port(h2, rp, bad)
        check('a recording naming an enhancement this build lacks: refused', rc != 0 and 'skip-intrx' in out, out[-400:])
        rc, out = port(r, '--record')
        data = open(rec, 'rb').read() if os.path.exists(rec) else b''
        check('a recording with none stays format 4', data[4:5] == b'\x04', data[:8])
        rc, out = port(h2, rp, rec, '--enhance', 'skip-intro')
        check('a replay of a format 4 recording refuses a timing enhancement', rc != 0 and 'presentation' in out, out[-400:])
    finally:
        shutil.rmtree(d, ignore_errors=True)


SCREEN = {'VGA', 'PAL', 'CRTC'}
# and the sections a project names as its renderer's working memory ([replay] renderer_sections; UW:
# GFX, the graphics engine's data segment), which a rendering enhancement changes by design; what
# it did to the game itself shows in the other sections
SCREEN |= set(R.CFG.raw.get('replay', {}).get('renderer_sections', []))


def state_diff(golden_cks, port_cks):
    """The checkpoints where a section other than the screen's differs: [(i, [sections])].
    golden_cks: golden.json's checkpoints; port_cks: [{'ck': header, 'secs': canon}]."""
    if len(golden_cks) != len(port_cks): return [(-1, [f'{len(port_cks)} checkpoints, not {len(golden_cks)}'])]
    out = []
    for i, (g, p) in enumerate(zip(golden_cks, port_cks)):
        if list(g['ck']) != list(p['ck']):
            out.append((i, ['header'])); continue
        keys = (set(g['secs']) | set(p['secs'])) - SCREEN
        bad = sorted(k for k in keys if g['secs'].get(k) != p['secs'].get(k))
        if bad: out.append((i, bad))
    return out


def run_checkpoints(rec, extra=(), stage=None):
    """The port's checkpoints replaying rec: [{'ck': header, 'secs': canon}]."""
    import golden as G
    d = tempfile.mkdtemp(prefix='enhcheck-')
    try:
        replay_port(rec, d, list(extra), stage=stage)
        return [{'ck': G.header(ck), 'secs': G.canon(ck)} for ck in R.read_dump(d)]
    finally:
        shutil.rmtree(d, ignore_errors=True)


def port_flags(kind):
    """The port's enhancements of one kind, from --enhance list."""
    d = tempfile.mkdtemp(prefix='enhcheck-')
    try:
        rc, out = port(d, '--enhance', 'list')
    finally:
        shutil.rmtree(d, ignore_errors=True)
    return [l.split()[0] for l in out.splitlines() if l.startswith('  ') and len(l.split()) > 1 and l.split()[1] == kind]


def presentation():
    import golden as G
    flags = port_flags('presentation')
    if not flags:
        say('presentation: the port has no presentation enhancement yet; nothing to replay')
        check('presentation: the list was read', port_flags('timing') != [], 'no enhancements listed at all')
        return
    sessions = sorted(f[:-4] for f in os.listdir(R.RC.sessions) if f.endswith('.rec'))
    # a session replayed from the saved game another writes ([replay] stage_from) runs after it,
    # with that saved game staged, as verify does
    order = [n for n in sessions if n not in G.STAGE_FROM] + [n for n in sessions if n in G.STAGE_FROM]
    # every presentation enhancement at once: each session replayed once with all of them, and
    # only a session that then differs from DOS replayed again with each alone, to name the one
    # (they change different things, so one undoing another's change is not a worry)
    # (the sessions side by side: first those that start from nothing, then those staged from
    # them; the replays of each flag alone, for the sessions that differ, side by side after)
    work = tempfile.mkdtemp(prefix='enhcheck-')
    try:
        def replay(name, flag, sub):
            d = os.path.join(work, sub, name); os.makedirs(d)
            stage = None
            if name in G.STAGE_FROM:
                sd = os.path.join(work, 'all', G.STAGE_FROM[name])
                stage = os.path.join(work, sub, name + '-stage'); os.makedirs(stage)
                for x in G.stage_dirs(sd): shutil.copytree(os.path.join(sd, x), os.path.join(stage, x))
            replay_port(G.rec_of(name), d, ['--enhance', flag], stage=stage)
            return [{'ck': G.header(ck), 'secs': G.canon(ck)} for ck in R.read_dump(d)]
        # a stage a setup session makes (a test's cheats: only the port replays it), first
        setups = sorted({G.STAGE_FROM[n] for n in order if n in G.STAGE_FROM and G.port_only(G.STAGE_FROM[n])})
        pmap(lambda n: replay_port(G.rec_of(n), os.path.join(work, 'all', n), []), setups)
        every = ','.join(flags)
        goldens = {name: G.load_golden(name) for name in order}
        order = [n for n in order if goldens[n]]
        diffs = {}
        for batch in ([n for n in order if n not in G.STAGE_FROM], [n for n in order if n in G.STAGE_FROM]):
            for name, got in zip(batch, pmap(lambda n: replay(n, every, 'all'), batch)):
                diffs[name] = state_diff(goldens[name]['checkpoints'], got)
        alone = [(name, flag) for name in order if diffs[name] for flag in flags]
        ones = dict(zip(alone, pmap(lambda nf: state_diff(goldens[nf[0]]['checkpoints'], replay(nf[0], nf[1], nf[1])), alone)))
        for name in order:
            diff = diffs[name]
            if not diff:
                check(f"{every}: {name} keeps DOS's game state", True, '')
                continue
            for flag in flags:
                one = ones[(name, flag)]
                check(f"{flag}: {name} keeps DOS's game state", not one, one[:3])
            check(f"{every} together: {name} keeps DOS's game state", False, diff[:3])
    finally:
        shutil.rmtree(work, ignore_errors=True)


def enh_dir(name): return os.path.join(R.RC.sessions, 'enhanced', name)


_stages, _stage_locks, _stage_top = {}, {}, []


def stage_of(name, work=None):
    """The saved game an enhanced session starts from: its stage_from file names a session,
    which is replayed (no enhancements) and its saved game copied into a directory of its own.
    None without. Each source session is replayed once a run, however many ask for it (all of
    them `items`: eight replays before); the directory is only read (a replay copies it into its
    home) and is removed when the process ends. With work (setcheck.py's), a copy of it is made
    in work/stage, and that is returned."""
    st = _stage(name)
    if work is None or st is None: return st
    shutil.copytree(st, os.path.join(work, 'stage'), dirs_exist_ok=True)
    return os.path.join(work, 'stage')


def _stage(name):
    import golden as G
    sf = os.path.join(enh_dir(name), 'stage_from')
    if not os.path.exists(sf): return None
    src = open(sf).read().strip()
    with _lock:
        if not _stage_top:
            _stage_top.append(tempfile.mkdtemp(prefix='enhcheck-stage-'))
            atexit.register(shutil.rmtree, _stage_top[0], ignore_errors=True)
        lk = _stage_locks.setdefault(src, threading.Lock())
    with lk:
        if src not in _stages:
            d = os.path.join(_stage_top[0], src, 'src'); os.makedirs(d, exist_ok=True)
            replay_port(G.rec_of(src), d, [])
            st = os.path.join(_stage_top[0], src, 'stage'); os.makedirs(st, exist_ok=True)
            for x in G.stage_dirs(d): shutil.copytree(os.path.join(d, x), os.path.join(st, x), dirs_exist_ok=True)
            _stages[src] = st
        return _stages[src]


def setup_dir(name): return os.path.join(R.RC.sessions, 'setup', name)


def record_session(name, flags=None, e=None):
    """Records enh_dir(name)/session.rec (or e's) from its session.script with session.flags (or
    flags), hidden, starting from its stage; returns the recording's path in a scratch directory.
    A script with cheats (a setup session's) is run with EXHUME_TEST_CHEATS=1."""
    e = e or enh_dir(name)
    flags = flags if flags is not None else open(os.path.join(e, 'session.flags')).read().strip()
    script_path = os.path.join(e, 'session.script')
    last = max([int(l.split()[0]) for l in open(script_path) if l.split() and l.split()[0].isdigit()] or [0])
    work = tempfile.mkdtemp(prefix='enhcheck-')
    stage = stage_of(name) if e == enh_dir(name) else None
    home = os.path.join(work, 'home'); os.makedirs(home)
    if stage: shutil.copytree(stage, home, dirs_exist_ok=True)
    data = R.port_data(work)
    env = R.port_env(); env.update(SDL_VIDEODRIVER='dummy', SDL_AUDIODRIVER='dummy')
    if any(len(l.split()) > 1 and l.split()[1] == 'cheat' for l in open(script_path) if not l.lstrip().startswith('#')):
        env['EXHUME_TEST_CHEATS'] = '1'
    cmd = [R.port_exe(), R.RC.port_data_flag, data, R.RC.port_home_flag, home, '--hidden', '--no-recording',
           '--record', '--sound', '0,0', '--input-script', script_path, '--exit-after', str(last + 3000)] + \
          (['--enhance', flags] if flags else [])
    subprocess.run(cmd, capture_output=True, env=env, timeout=600)
    return os.path.join(home, 'RECORD.OUT'), os.path.join(home, *R.RC.cfg_path.replace('\\', '/').split('/')), work


def sha(path): return hashlib.sha256(open(path, 'rb').read()).hexdigest()


def baseline(args):
    mode = args[0] if args else 'check'
    if mode not in ('check', 'make', 'record'): sys.exit(__doc__)
    root = os.path.join(R.RC.sessions, 'enhanced')
    names = args[1:] or (sorted(n for n in os.listdir(root) if os.path.isdir(os.path.join(root, n))) if os.path.isdir(root) else [])
    if mode == 'check':
        # the sessions' replays side by side, then their checks in order
        got = dict(zip(names, pmap(lambda n: run_checkpoints(os.path.join(enh_dir(n), 'session.rec'), stage=stage_of(n)), names)))
    for name in names:
        rec = os.path.join(enh_dir(name), 'session.rec'); gp = os.path.join(enh_dir(name), 'golden.json')
        stage = stage_of(name)
        if mode == 'record':
            r, cfg, w = record_session(name)
            check(f'{name}: recorded from its script', os.path.exists(r), r)
            if os.path.exists(r):
                shutil.copy(r, rec)
                if os.path.exists(cfg): shutil.copy(cfg, os.path.join(enh_dir(name), 'session.cfg'))
                say(f'wrote {os.path.relpath(rec, R.root)}')
            # that the session exercises its flag is shown once by hand when it is made (screenshots
            # with and without it at the same moment; the commit records it): two recordings of
            # one script differ in timing anyway, so comparing them would prove nothing
            shutil.rmtree(w, ignore_errors=True)
        elif mode == 'make':
            a, b = pmap(lambda _: run_checkpoints(rec, stage=stage), (1, 2))     # two runs, side by side
            check(f'{name}: the port twice identical', a == b and a, f'{len(a)} and {len(b)} checkpoints')
            if a != b or not a: continue
            meta = {'format': 1, 'session': name, 'made_by': 'port',
                    'note': 'made by the port, not DOS: a regression baseline for an enhancement DOS does not have',
                    'enhancements': R.read_log(rec)[0].get('ENH', []),
                    'recording': {'path': os.path.relpath(rec, R.root), 'sha256': sha(rec)}}
            text = json.dumps(meta, indent=1)
            lines = [json.dumps(c, separators=(',', ':')) for c in a]
            text = text[:text.rindex('}')].rstrip() + ',\n "checkpoints": [\n  ' + ',\n  '.join(lines) + '\n ]\n}\n'
            open(gp, 'w').write(text)
            say(f'wrote {os.path.relpath(gp, R.root)}: {len(a)} checkpoints')
        elif mode == 'check':
            g = json.load(open(gp))
            check(f'{name}: made by the port, labelled so', g.get('made_by') == 'port')
            check(f'{name}: its recording unchanged', g['recording']['sha256'] == sha(rec))
            diff = [i for i, (x, y) in enumerate(zip(g['checkpoints'], got[name])) if x != y]
            check(f'{name}: the port as its baseline', len(got[name]) == len(g['checkpoints']) and not diff,
                  f'{len(got[name])} checkpoints, not {len(g["checkpoints"])}; differ at {diff[:5]}')


def setup(args):
    """The setup sessions (tests/replay/setup/NAME: session.script, session.rec, session.cfg):
    port-made, from a new game, with a test's cheats (format 6), each writing the saved game
    another session starts from (its stage_from). record: from the script; check: the
    recording carries its cheats and replays twice to the same saved games."""
    import golden as G
    mode = args[0] if args else 'check'
    if mode not in ('check', 'record'): sys.exit(__doc__)
    root = os.path.join(R.RC.sessions, 'setup')
    names = args[1:] or (sorted(n for n in os.listdir(root) if os.path.isdir(os.path.join(root, n))) if os.path.isdir(root) else [])
    for name in names:
        e = setup_dir(name); rec = os.path.join(e, 'session.rec')
        if mode == 'record':
            r, cfg, w = record_session(name, '', e)
            ok = os.path.exists(r) and R.is_cheats(r)
            check(f'setup/{name}: recorded from its script, with its cheats (format 6)', ok, r)
            if ok:
                shutil.copy(r, rec)
                if os.path.exists(cfg): shutil.copy(cfg, os.path.join(e, 'session.cfg'))
                say(f'wrote {os.path.relpath(rec, R.root)}: ' + R.log_summary(rec))
            shutil.rmtree(w, ignore_errors=True)
            continue
        cheats = R.read_log(rec)[0].get('CHEAT', []) if R.is_cheats(rec) else []
        check(f'setup/{name}: a format 6 recording whose cheats ran', bool(cheats), rec)
        work = tempfile.mkdtemp(prefix='enhcheck-')
        try:
            dirs = [os.path.join(work, str(k)) for k in (1, 2)]
            pmap(lambda d: replay_port(rec, d, []), dirs)
            a, b = (G.save_hashes(d) for d in dirs)
            check(f'setup/{name}: replayed twice, the same saved game', a and a == b, (len(a), len(b)))
        finally:
            shutil.rmtree(work, ignore_errors=True)


def png_pixels(data):
    """The decompressed image data of a PNG's bytes (the port's screenshots: one IDAT stream)."""
    import zlib
    i, idat = 8, b''
    while i + 8 <= len(data):
        n = struct.unpack('>I', data[i:i + 4])[0]
        if data[i + 4:i + 8] == b'IDAT': idat += data[i + 8:i + 8 + n]
        i += 12 + n
    return zlib.decompress(idat) if idat else b''


def differ(a, b):
    """The fraction of two screenshots' image bytes that differ (1.0 when either is missing)."""
    a, b = (png_pixels(x) if x[:4] == b'\x89PNG' else x for x in (a, b))
    if not a or len(a) != len(b): return 1.0
    return sum(1 for x, y in zip(a, b) if x != y) / len(a)


def script():
    d = tempfile.mkdtemp(prefix='enhcheck-')
    try:
        h = os.path.join(d, 'home'); os.makedirs(h)
        bad = os.path.join(d, 'bad.script'); open(bad, 'w').write('# x\n100 key F1\n200 jump 3\n')
        rc, out = port(h, '--input-script', bad)
        check('a bad script line stops the run, naming it', rc != 0 and 'bad.script:3' in out, out[-300:])
        rc, out = port(h, '--input-script', os.path.join(d, 'missing.script'))
        check('a missing script stops the run', rc != 0 and 'missing.script' in out, out[-300:])
        p = os.path.join(d, 'player'); os.makedirs(p)
        rc, out = port(p, '--enhance', 'skip-intro', '--input-script', os.path.join(d, 'missing.script'), hidden=False)
        check('a bad script stops a player\'s run before it saves anything', rc != 0 and 'enhance=' not in settings(p), settings(p))
        # cheats (runtime/port/sys/cheat.c): a test's alone, refused unless EXHUME_TEST_CHEATS=1
        ch = os.path.join(d, 'cheat.script'); open(ch, 'w').write('500 key space\n900 cheat set str 10\n')
        rc, out = port(h, '--input-script', ch, env={'EXHUME_TEST_CHEATS': None})
        check('a cheat line is refused without EXHUME_TEST_CHEATS=1, naming it',
              rc != 0 and 'cheat.script:2' in out and 'EXHUME_TEST_CHEATS' in out, out[-300:])
        bc = os.path.join(d, 'badcheat.script'); open(bc, 'w').write('500 cheat fly 3\n')
        rc, out = port(h, '--input-script', bc, env={'EXHUME_TEST_CHEATS': '1'})
        check('an unknown cheat stops the run, listing the cheats', rc != 0 and 'badcheat.script:1' in out and 'goto' in out, out[-300:])
        r = os.path.join(d, 'crec'); os.makedirs(r)
        rc, out = port(r, '--record', '--input-script', ch, env={'EXHUME_TEST_CHEATS': '1'})
        rec = os.path.join(r, 'RECORD.OUT')
        data = open(rec, 'rb').read(5) if os.path.exists(rec) else b''
        check('a recording whose script has cheats is format 6', rc == 0 and data[4:5] == b'\x06', (rc, data, out[-300:]))
        if data:
            kept = os.path.join(d, 'cheats.rec'); shutil.copy(rec, kept)
            h3 = os.path.join(d, 'h3'); os.makedirs(h3)
            rc, out = port(h3, R.RC.port_replay_flag, kept, env={'EXHUME_TEST_CHEATS': None})
            check('its replay is refused without EXHUME_TEST_CHEATS=1', rc != 0 and 'EXHUME_TEST_CHEATS' in out, out[-300:])
        good = os.path.join(d, 'k.script'); open(good, 'w').write('500 key space\n')
        r = os.path.join(d, 'rec'); os.makedirs(r)
        rc, out = port(r, '--record', '--input-script', good)
        rec = os.path.join(r, 'RECORD.OUT')
        s = R.read_log(rec)[0] if os.path.exists(rec) else {}
        keys = [v for _, v in s.get('KEY', [])]
        # wrap-menu: from the start menu's first item (home), up then enter opens the last item
        # where without it the selection stays on the first (the introduction): the screens differ
        m = os.path.join(d, 'menu.script'); open(m, 'w').write('3000 key home\n3300 key up\n3600 key enter\n')
        shots = []
        for flags in ('skip-intro,wrap-menu', 'skip-intro'):
            w = os.path.join(d, 'w' + str(len(shots))); os.makedirs(w)
            png = os.path.join(d, f'menu{len(shots)}.png')
            port(w, '--enhance', flags, '--sound', '0,0', '--input-script', m, '--screenshot-after', '7000',
                 '--screenshot', png, exit_after=7500, timed=True)
            shots.append(open(png, 'rb').read() if os.path.exists(png) else b'')
        # and positively: the screen is the one end (the last item, directly) gives, taken at 7 s,
        # after the screen's fade-in (the screenshot's time is the wall clock's, the script's the PIT's);
        # nearly the same (a colour cycle may be caught at another moment), and unlike no flag's
        e = os.path.join(d, 'end.script'); open(e, 'w').write('3000 key home\n3300 key end\n3600 key enter\n')
        w = os.path.join(d, 'wend'); os.makedirs(w); png = os.path.join(d, 'menuend.png')
        port(w, '--enhance', 'skip-intro', '--sound', '0,0', '--input-script', e, '--screenshot-after', '7000',
             '--screenshot', png, exit_after=7500, timed=True)
        shots.append(open(png, 'rb').read() if os.path.exists(png) else b'')
        check('wrap-menu: up from the first item opens the last, not the first',
              differ(shots[0], shots[2]) < 0.10 and differ(shots[0], shots[1]) > 0.50,
              f'differs from end by {differ(shots[0], shots[2]):.3f}, from no flag by {differ(shots[0], shots[1]):.3f}')
        check('a scripted key reaches the game (the recording holds it)',
              any(v & 0xFF == 0x20 or (v >> 8) == 0x39 for v in keys), [hex(v) for v in keys[:12]])
        # look DX DY: relative motion, as a captured mouse gives (mouse-look), not a position
        lk = os.path.join(d, 'look.script'); open(lk, 'w').write('500 look 10 0\n')
        r = os.path.join(d, 'lrec'); os.makedirs(r)
        rc, out = port(r, '--record', '--input-script', lk)
        rec = os.path.join(r, 'RECORD.OUT')
        mouse = R.read_log(rec)[0].get('MOUSE', []) if os.path.exists(rec) else []
        check('a scripted look reaches the game as mouse motion (the recording holds 10, 0)',
              rc == 0 and (10, 0) in [v for _, v in mouse], f'exit {rc}; MOUSE {mouse[:6]}; {out[-200:]}')
    finally:
        shutil.rmtree(d, ignore_errors=True)


def coverage():
    """--enhance perspective's mapper covers exactly the original's pixels: with the project's texture
    probe (<PORT>_TEXTURE_PROBE: each face drawn in a colour of its own), the screen at every checkpoint
    of [replay] coverage_session, dumped in full, is the same with the enhancement on and off."""
    name = R.CFG.raw.get('replay', {}).get('coverage_session')
    if not name: return
    import golden as G
    probe = R.RC.port_name.upper() + '_TEXTURE_PROBE'
    def screens(on):                    # the two runs side by side
        d = tempfile.mkdtemp(prefix='enhcheck-')
        try:
            replay_port(G.rec_of(name), d, ['--enhance', 'perspective'] if on else [], env={'UWRPFULL': '0', probe: '1'})
            return [ck['secs'].get('VGA ') for ck in R.read_dump(d)]
        finally:
            shutil.rmtree(d, ignore_errors=True)
    a, b = pmap(screens, (True, False))
    bad = [i for i, (x, y) in enumerate(zip(a, b)) if x is None or x != y]
    check(f'perspective covers the original mappers\' pixels exactly ({name}, {len(b)} checkpoints)',
          len(a) == len(b) and a and not bad, f'{len(a)} and {len(b)} checkpoints; differ at {bad[:8]}')


# the colour the hole probe clears the frame buffer to, one the project's 3D view never draws
# ([replay] hole_mark; UW1 42, UW2 173, found by counting every colour in the sessions' frames);
# holes checks it stays unused
HOLE_MARK = int(R.CFG.raw.get('replay', {}).get('hole_mark', 42))


def holes():
    """--enhance wide-pitch draws what is behind the player, so a steep look fills holes the view
    ahead leaves: the wide-pitch baseline session replayed with the project's hole probe
    (<PORT>_HOLE_PROBE: the frame buffer cleared to HOLE_MARK before each frame, and after it a
    'hole-probe: pitch P holes N' line on stderr), once as it is and once with the back pass left
    out (<PORT>_NO_BACK_PASS). The original game itself leaves pixels uncovered in every frame (the
    buffer's undrawn columns at least, and in some frames gaps of its own at the original pitches),
    so the test is not zero but, over the frames beyond the original's pitch: none with more holes
    than without the back pass, and a tenth or fewer with any. With the probe off, no report, and
    the mark drawn nowhere."""
    rec = os.path.join(enh_dir('wide-pitch'), 'session.rec')
    if not os.path.exists(rec): return
    name = R.RC.port_name.upper()
    probe, no_back = name + '_HOLE_PROBE', name + '_NO_BACK_PASS'
    frames, unused = {}, []
    stage = stage_of('wide-pitch')
    def one(job):                       # the three runs side by side, each with its own switches
        run, env = job
        env = {k: env.get(k) for k in (probe, no_back, 'UWRPFB')}       # (None: unset)
        work = tempfile.mkdtemp(prefix='enhcheck-')
        try:
            d = os.path.join(work, 'run'); os.makedirs(d)
            replay_port(rec, d, [], stage=stage, env=env)
            log = open(os.path.join(d, 'port.log'), errors='replace').read()
            fr = [(int(p), int(n)) for p, n in re.findall(r'hole-probe: pitch (-?\d+) holes (\d+)', log)]
            # the mark in the frames as drawn (UWRPFB's checkpoints)
            un = [ck['secs']['FBUF'][2:].count(bytes([HOLE_MARK])) for ck in R.read_dump(d) if 'FBUF' in ck['secs']] \
                if run == 'unprobed' else None
            return run, fr, un
        finally:
            shutil.rmtree(work, ignore_errors=True)
    for run, fr, un in pmap(one, (('unprobed', {'UWRPFB': '1'}), ('without', {probe: str(HOLE_MARK), no_back: '1'}),
                                  ('with', {probe: str(HOLE_MARK)}))):
        frames[run] = fr
        if un is not None: unused = un
    wo, w = frames['without'], frames['with']
    check('the hole probe reports nothing when off', not frames['unprobed'], f'{len(frames["unprobed"])} reports')
    check(f'the hole mark ({HOLE_MARK}) is a colour the session never draws', unused and max(unused) == 0,
          f'{len(unused)} frames; up to {max(unused or [0])} pixels of it')
    steep = [i for i, (p, _) in enumerate(w) if abs(p) > 0x1000]
    same = len(w) == len(wo) and all(a[0] == b[0] for a, b in zip(w, wo))
    check('wide-pitch: the session looks beyond the original pitch, the same frames with and without the back pass',
          steep and same, f'{len(steep)} steep frames of {len(w)}; {len(wo)} without')
    if not (steep and same): return
    worse = [w[i] for i in steep if w[i][1] > wo[i][1]]
    check('wide-pitch: the back pass leaves no steep frame with more holes than without it', not worse,
          f'worse at {worse[:6]}')
    # a frame "has holes" when it has more than the session's usual count (the buffer's undrawn
    # columns: UW1 112, UW2 466)
    floor = max(set(n for _, n in wo), key=[n for _, n in wo].count)
    hw, hwo = sum(1 for i in steep if w[i][1] > floor), sum(1 for i in steep if wo[i][1] > floor)
    check('wide-pitch: the back pass fills the holes (steep frames with any, a tenth or fewer of those without it)',
          hwo and hw * 10 <= hwo,
          f'{hw} steep frames of {len(steep)} with holes with it, {hwo} without; most in a frame '
          f'{max(w[i][1] for i in steep) - floor} with, {max(wo[i][1] for i in steep) - floor} without')


# The scripted screens of looking and keys: each a recording under tests/replay/checks, made once
# by `checks record` (the script played live from the staged saved game, ending `after` ms from the
# start, with the flags, the environment and any settings lines) and committed; the checks replay
# it, which is quick and exact, and compare the screen of its end checkpoint (the VGA memory
# through the palette, as replay.py show draws it).
CHECKS = os.path.join(R.RC.sessions, 'checks')
RECORDING = False


def shot_run(work, stage, name, flags, lines, after, settings=None, env=None):
    """The screen at the end of CHECKS/name.rec replayed (recorded first when RECORDING), as
    bytes of RGB; env: the test switches of the run (and of its recording)."""
    rec = os.path.join(CHECKS, name + '.rec')
    if RECORDING:
        h = os.path.join(work, 'rec-' + name)
        shutil.rmtree(h, ignore_errors=True)
        shutil.copytree(stage, h) if stage else os.makedirs(h)
        if settings:
            open(os.path.join(h, R.RC.port_name + '.cfg'), 'a').write(settings)
        sp = os.path.join(work, name + '.script')
        open(sp, 'w').write('3000 key enter\n4500 key enter\n' + ''.join(l + '\n' for l in lines))
        penv = R.port_env(); penv.update(SDL_VIDEODRIVER='dummy', SDL_AUDIODRIVER='dummy')
        for k, v in (env or {}).items():
            if v is None: penv.pop(k, None)
            else: penv[k] = v
        cmd = [R.port_exe(), R.RC.port_data_flag, R.port_data(work), R.RC.port_home_flag, h, '--hidden',
               '--no-recording', '--record', '--sound', '0,0', '--input-script', sp, '--exit-after', str(after),
               '--enhance', flags]
        subprocess.run(cmd, capture_output=True, env=penv, timeout=300)
        os.makedirs(CHECKS, exist_ok=True)
        if os.path.exists(os.path.join(h, 'RECORD.OUT')):
            shutil.copy(os.path.join(h, 'RECORD.OUT'), rec)
            cfg = os.path.join(h, *R.RC.cfg_path.replace('\\', '/').split('/'))
            if os.path.exists(cfg): shutil.copy(cfg, os.path.join(CHECKS, name + '.cfg'))
    if not os.path.exists(rec): return b''
    d = os.path.join(work, 'replay-' + name)
    shutil.rmtree(d, ignore_errors=True); os.makedirs(d)
    replay_port(rec, d, [], stage=stage, env=env)
    full = [ck for ck in R.read_dump(d) if 'VGA ' in ck['secs']] if os.path.exists(os.path.join(d, 'STATE.OUT')) else []
    if not full: return b''
    pix, _ = R.scanout(full[-1]['secs'])
    pal = full[-1]['secs']['PAL ']
    return b''.join(pal[3 * p:3 * p + 3] for p in pix)


def looking():
    """--enhance mouse-look and invert-look: from the mouse-look session's saved game, the ` key and
    then mouse motion (the input script's look) turn the view, where without the key the same
    motion only moves the pointer; invert-look pitches it the other way."""
    if not os.path.isdir(enh_dir('mouse-look')): return
    work = tempfile.mkdtemp(prefix='enhcheck-')
    try:
        stage = stage_of('mouse-look')
        # look-speed (the settings file's) is clamped to 10..400: 0 turns as 10 does, 100000 as 400
        runs = (('on', 'skip-intro,mouse-look', 1, None),
                ('untoggled', 'skip-intro,mouse-look', 0, None),
                ('inverted', 'skip-intro,mouse-look,invert-look', 1, None),
                ('speed0', 'skip-intro,mouse-look', 1, '0'), ('speed10', 'skip-intro,mouse-look', 1, '10'),
                ('speedhuge', 'skip-intro,mouse-look', 1, '100000'),
                ('speed400', 'skip-intro,mouse-look', 1, '400'))
        # side by side, but one after another when recording (live runs)
        shots = dict(zip((r[0] for r in runs), pmap(lambda r: shot_run(
            work, stage, 'look-' + r[0], r[1], (['9000 key grave'] if r[2] else []) + ['9500 look 200 0', '10000 look 0 -40'],
            12000, f'look-speed={r[3]}\n' if r[3] is not None else None), runs, serial=RECORDING)))
        # the 3D view is about a quarter of the screen, so a turned view differs by about that
        check('mouse-look: after the ` key the mouse turns the view (unlike the same motion without it)',
              differ(shots['on'], shots['untoggled']) > 0.15, f'differs by {differ(shots["on"], shots["untoggled"]):.3f}')
        check('invert-look: the same motion pitches the view the other way',
              differ(shots['on'], shots['inverted']) > 0.15, f'differs by {differ(shots["on"], shots["inverted"]):.3f}')
        lo, hi = differ(shots['speed0'], shots['speed10']), differ(shots['speedhuge'], shots['speed400'])
        check('mouse-look: look-speed is clamped to 10..400 (0 turns as 10, 100000 as 400, and 10 unlike 400)',
              lo < 0.05 and hi < 0.05 and differ(shots['speed10'], shots['speed400']) > 0.15,
              f'0 against 10 {lo:.3f}, 100000 against 400 {hi:.3f}, 10 against 400 {differ(shots["speed10"], shots["speed400"]):.3f}')
    finally:
        shutil.rmtree(work, ignore_errors=True)


def keys():
    """--enhance modern-keys and rune-keys: each key does its job, from the modern-keys session's
    saved game, by screenshots against the same moment without the key (or without the flag)."""
    if not os.path.isdir(enh_dir('modern-keys')): return
    work = tempfile.mkdtemp(prefix='enhcheck-')
    try:
        stage = stage_of('modern-keys')
        shots, wanted = {}, {}
        def shot(name, flags, lines, after=12000, env=None):
            if getattr(_tl, 'planning', False):      # the first pass: only listing them
                wanted.setdefault(name, (name, flags, lines, after, env))
                return b''
            if name not in shots:                   # a name is one recording: reused
                shots[name] = shot_run(work, stage, 'keys-' + name, flags, lines, after, env=env)
            return shots[name]
        # the checks run twice: first with every check and every screen a blank (no check
        # counted, no port run), which lists the screens they ask for; those are then replayed
        # side by side, and the second pass checks them (a screen the first pass missed, as one
        # asked for only on some outcome would be, is replayed when the second asks for it).
        # Recording runs live, so one at a time, in the second pass alone.
        if not RECORDING:
            _tl.planning = True
            try:
                keys_checks(shot)
            finally:
                _tl.planning = False
            for name, got in zip(wanted, pmap(lambda w: shot_run(work, stage, 'keys-' + w[0], *w[1:4], env=w[4]),
                                              wanted.values())):
                shots[name] = got
        keys_checks(shot)
    finally:
        shutil.rmtree(work, ignore_errors=True)


def keys_checks(shot):
    """keys' checks, with shot(name, flags, lines, after=12000, env=None) giving each screen."""
    mk = 'skip-intro,modern-keys'
    still = shot('still', mk, [])
    # each moved key must do what the original's key for that movement does: closer to it
    # (held as long, without the flag) than to what the same key does without the flag
    hold = lambda k: [f'9000 down {k}', f'10500 up {k}']
    for key, orig, what in (('s', 'x', 'backs'), ('a', 'z', 'slides left'), ('d', 'c', 'slides right'),
                            ('left', 'a', 'turns left'), ('x', 's', 'walks')):
        got = shot('k-' + key, mk, hold(key))
        same = shot('o-' + orig, 'skip-intro', hold(orig))
        other = shot('o-' + key, 'skip-intro', hold(key))
        check(f'modern-keys: {key} {what} (as the original {orig})', differ(got, same) < differ(got, other),
              f'from the original {orig} {differ(got, same):.3f}, from the original {key} {differ(got, other):.3f}')
    # Shift and Ctrl are the fly keys, which do nothing on the ground (UltimaHacks' interpretScancode),
    # so Shift+W runs as W does
    sw = shot('k-shift-w', mk, ['9000 down shift', '9100 down w', '10500 up w', '10600 up shift'])
    w = shot('k-w', mk, hold('w'))
    check('modern-keys: Shift+W runs as W does (Shift flies only when flying)', differ(sw, w) < differ(sw, still),
          f'from W {differ(sw, w):.3f}, from standing {differ(sw, still):.3f}')
    # a lone Shift (held a moment, as a press is) jumps, as the original's J: the jump shows for a
    # moment only, so several moments are taken; at one where J is in the air, Shift is too
    seen = []
    for t in (9100, 9200, 9300, 9400):
        js = shot(f'k-shift{t}', mk, ['9000 down shift', '9300 up shift'], t)
        jj = shot(f'o-j{t}', 'skip-intro', ['9000 key j'], t)
        j0 = shot(f'still-{t}', mk, [], t)
        if differ(jj, j0) > 0:
            seen.append((t, differ(js, jj), differ(js, j0)))
    # (the two jumps can start a frame apart, so at one moment one may have landed: any moment)
    check('modern-keys: Shift jumps (as the original J)', seen and any(a < b for _, a, b in seen),
          f'moments J was in the air, (from J, from standing): {seen}')
    # the new actions: each changes the screen where the same key without the flag does not
    # (the map most of it, a panel a tenth, a few lines of text in the scroll 0.4% to 2%;
    # the same script twice gives the same screen here, measured)
    for key, what, least in (('z', 'opens the map', 0.10), ('r', 'flips to the rune bag', 0.02),
                             ('f', 'flips to the character panel', 0.02), ('up', 'pitches the view', 0.02),
                             ('g', 'clicks the compass (its lines in the scroll)', 0.002),
                             ('h', 'clicks the flasks (their lines in the scroll)', 0.002),
                             ('q', 'looks at what is under the cursor (a line in the scroll)', 0.002)):
        on = shot('a-' + key, mk, [f'9000 key {key}'])
        off = shot('o1-' + key, 'skip-intro', [f'9000 key {key}'])
        check(f'modern-keys: {key} {what}', differ(on, off) > least,
              f'from the flag off {differ(on, off):.4f} (at least {least})')
    m1 = shot('m-z', mk, ['9000 key z'])
    m1b = shot('m-z2', mk, ['9000 key z', '10000 key 4'])        # a key the map ignores
    m2 = shot('m-zs', mk, ['9000 key z', '10000 key s'])
    check('modern-keys: S on the map shows the next level (its label at least)', differ(m1, m2) > differ(m1, m1b),
          f'from the first level {differ(m1, m2):.4f}, a repeat {differ(m1, m1b):.4f}')
    mz = shot('m-zz', mk, ['9000 key z', '10000 key z'])
    # (UW2's map screen itself varies between runs, by about 0.034: half as much again allowed)
    check('modern-keys: Z on the map does nothing (bound for the view only)', differ(m1, mz) <= differ(m1, m1b) * 1.5 + 0.001,
          f'from the map {differ(m1, mz):.4f}, a repeat {differ(m1, m1b):.4f}')
    if R.RC.port_name == 'uw2port':                 # UW2's worlds: D the previous, A the next
        md = shot('m-zd', mk, ['9000 key z', '10000 key d'])
        ma = shot('m-za', mk, ['9000 key z', '10000 key a'])
        check('modern-keys: D and A on the map show the previous and next world', differ(m1, md) > differ(m1, m1b)
              and differ(m1, ma) > differ(m1, m1b) and differ(md, ma) > 0,    # unvisited worlds: only the gem's lit facet tells them apart
              f'D {differ(m1, md):.4f}, A {differ(m1, ma):.4f}, D against A {differ(md, ma):.4f}, a repeat {differ(m1, m1b):.4f}')
    # the attack keys act in fight mode (the icon of deal_with_icons' mode 1: F5 in UW1, F1 in
    # UW2); Space is the last type, slash at first: as ;
    fk = {'uw2port': 'f1'}.get(R.RC.port_name, 'f5')
    fight = lambda k: [f'9000 key {fk}'] + ([f'9500 down {k}', f'10500 up {k}'] if k else [])
    sp, semi, f5 = shot('f-space', mk, fight('space'), 11000), shot('f-semi', mk, fight(';'), 11000), shot('f-none', mk, fight(None), 11000)
    # each against fight mode alone (Space and ; are separate recordings, so their swings are
    # caught at frames that need not match): both swing
    check('modern-keys: Space swings, as ; does', differ(sp, f5) > 0.002 and differ(semi, f5) > 0.002,
          f'Space from fight mode alone {differ(sp, f5):.4f}, ; from it {differ(semi, f5):.4f}')
    # rune-keys: the staged player has no runes (both games), so every rune key is refused and
    # leaves the screen as it was; that a rune the player has goes on the shelf was shown once by
    # hand with the runes granted (the commit says so). Ctrl and Alt together hold movement.
    rk = 'skip-intro,rune-keys'
    chord = lambda keys: ['9000 down ctrl', '9050 down alt'] + [f'{9100 + 200 * i} key {k}' for i, k in enumerate(keys)] + \
                         [f'{9200 + 200 * len(keys)} up alt', f'{9250 + 200 * len(keys)} up ctrl']
    base = shot('r-none', rk, chord([]))
    base2 = shot('r-none2', rk, chord(['f12']))                # a key nothing binds: the repeat noise
    got = shot('r-lack', rk, chord(['a', 'b', 'c']))
    check('rune-keys: runes the player lacks are refused (the screen as it was)', differ(got, base) <= differ(base, base2),
          f'{differ(got, base):.4f}, a repeat {differ(base, base2):.4f}')
    both = 'skip-intro,modern-keys,rune-keys'
    got = shot('r-ctrlaltw', both, ['9000 down ctrl', '9050 down alt', '9100 down w', '10500 up w', '10600 up alt', '10650 up ctrl'])
    b0 = shot('r-none-both', both, chord([]))
    check('rune-keys: Ctrl+Alt+W does not move (with modern-keys, where Ctrl alone would not stop it)',
          differ(got, b0) <= max(differ(base, base2), 0.01), f'{differ(got, b0):.4f}')
    # the runes the player has: the test switch <PORT>_GRANT_RUNES gives every rune at the first
    # rune key (the staged player has none)
    grant = {R.RC.port_name.upper() + '_GRANT_RUNES': '1'}
    g0 = shot('g-none', rk, chord(['f12']), env=grant)
    g1 = shot('g-a', rk, chord(['a']), env=grant)
    g4 = shot('g-abcd', rk, chord(['a', 'b', 'c', 'd']), env=grant)
    g3 = shot('g-bcd', rk, chord(['b', 'c', 'd']), env=grant)
    gc = shot('g-a-bs', rk, chord(['a', 'backspace']), env=grant)
    check('rune-keys: a rune the player has goes on the shelf', differ(g1, g0) > max(differ(base, base2), 0.0005),
          f'{differ(g1, g0):.4f}')
    check('rune-keys: a fourth rune pushes the oldest off (as the last three)', differ(g4, g3) <= differ(base, base2),
          f'{differ(g4, g3):.4f}')
    check('rune-keys: Backspace clears the shelf', differ(gc, g0) <= differ(base, base2), f'{differ(gc, g0):.4f}')


def main(argv):
    global JOBS, _slots, RECORDING
    argv = list(argv)
    for i, a in enumerate(argv):
        if a == '-j' and i + 1 < len(argv) and argv[i + 1].isdigit():
            JOBS = max(1, int(argv[i + 1])); del argv[i:i + 2]; break
        if a.startswith('-j') and a[2:].isdigit():
            JOBS = max(1, int(a[2:])); del argv[i]; break
    _slots = Slots(JOBS)
    cmd = argv[0] if argv else 'selftest'
    one = {'selftest': selftest, 'registry': registry, 'script': script, 'coverage': coverage, 'holes': holes,
           'looking': looking, 'keys': keys, 'presentation': presentation}
    if cmd in one: run_groups([(cmd, one[cmd])])
    elif cmd == 'checks' and argv[1:2] == ['record']:
        RECORDING = True
        run_groups([('looking', looking)]); run_groups([('keys', keys)])     # live: one after the other
    elif cmd == 'setup':
        if argv[1:2] and argv[1] not in ('check', 'record'): sys.exit(__doc__)
        run_groups([('setup', lambda: setup(argv[1:]))])
    elif cmd == 'baseline':
        if argv[1:2] and argv[1] not in ('check', 'make', 'record'): sys.exit(__doc__)   # before the group's thread
        run_groups([('baseline', lambda: baseline(argv[1:]))])
    elif cmd == 'all':
        d = tempfile.mkdtemp(prefix='enhcheck-')
        rc, out = port(d, '--enhance', 'list'); shutil.rmtree(d, ignore_errors=True)
        declared = os.path.isdir(os.path.join(R.RC.sessions, 'enhanced'))   # the project has some
        if rc != 0 or 'Enhancements for' not in out:
            if not declared:
                print('enhcheck: the port has no enhancements (no --enhance list, no tests/replay/enhanced): nothing to check')
                return 0
            check('the port lists its enhancements (--enhance list), as tests/replay/enhanced says it has some',
                  False, f'exit {rc}: {out[-300:]}')
        else:
            run_groups([('selftest', selftest), ('registry', registry), ('script', script),
                        ('presentation', presentation), ('coverage', coverage), ('holes', holes),
                        ('looking', looking), ('keys', keys), ('baseline', lambda: baseline(['check'])),
                        ('setup', lambda: setup(['check']))])
    else: sys.exit(__doc__)
    n = len(results); bad = results.count(False)
    print(f'enhcheck: {n - bad} of {n} checks pass')
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main(R.ARGV))
