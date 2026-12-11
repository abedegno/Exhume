"""Unit tests for gocmpx.py, the function comparator.

The fixture module `shop` is copied to a temporary directory, edited there and built with the
host's Go for linux/amd64 (with -trimpath, so file names do not depend on the directory). The
repository's copy is never touched. The test of padding between an internally and an externally
linked build needs a C compiler that targets linux/amd64 and is skipped without one; the rule
itself is also tested on hand-made bytes.
"""
import itertools
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
PROFILE = os.path.dirname(TESTS_DIR)
FIXTURE = os.path.join(TESTS_DIR, 'fixtures', 'shop')
sys.path.insert(0, os.path.join(PROFILE, 'tools'))
sys.path.insert(0, TESTS_DIR)

import gobin
import gocmpx
from test_gobin import amd64_c_compiler, go_env

TOTAL = 'shop/cart.Total'
ORIGINAL = ()


class Edit:
    """A change to the fixture's sources: a name that identifies it, and a function that edits a
    {path: text} dict in place."""

    def __init__(self, key, fn):
        self.key, self.fn = key, fn


def add_blank_line_above(func):
    return Edit(('blank', func), lambda files: files.update({'cart/cart.go': files[
        'cart/cart.go'].replace('// %s is' % func, '\n// %s is' % func)}))


def replace(old, new, path='cart/cart.go'):
    return Edit(('replace', old, new, path), lambda files: files.update({path: files[
        path].replace(old, new)}))


def add_function(source):
    """Add a function that runs at start-up, in a file that sorts before cart.go."""
    return Edit(('add', source), lambda files: files.update({
        'cart/aaa.go': 'package cart\n\n//go:noinline\n%s\n\nfunc init() { Spare() }\n' % source}))


def call_helper(which, as_value=False):
    """Total starts by calling helperA or helperB, which both exist in the source; as a value, it
    passes the function to a sink instead of calling it."""
    return Edit(('helper', which, as_value), lambda files: files.update({
        'cart/helpers.go': 'package cart\n\nimport "fmt"\n\n//go:noinline\nfunc helperA() int { return 1 }\n\n'
                           '//go:noinline\nfunc helperB() int { return 2 }\n\n'
                           '//go:noinline\nfunc sink(f func() int) int { return len(fmt.Sprint(f)) }\n',
        'cart/cart.go': files['cart/cart.go'].replace('total := 0', 'total := %s' % (
            'sink(%s)' % which if as_value else which + '()'))}))


WORDS = '''package cart

type Shape interface{ Area() int }

type Box struct{ W, H int }

type Disc struct{ R, Pad int }

func (b Box) Area() int  { return b.W * b.H }
func (d Disc) Area() int { return d.R * d.R * 3 }

var boxV Box
var discV Disc

// Counter is a global that Bump reads and writes.
var Counter int

//go:noinline
func Greet(n int) string {
	if n > 2 {
		return "%(greet)s"
	}
	return "hi"
}

//go:noinline
func IsFruit(s string) bool { return s == "%(apple)s" || s == "a much longer word to compare" }

//go:noinline
func Wrap(n int) any { return %(wrap)s{n, n} }

//go:noinline
func Pick() Shape { return &%(pick)s }

//go:noinline
func Bump() int {
	Counter++
	return Counter
}

//go:noinline
func Rev(s string, n int) int { return len(s) + n }

// Backwards loads the length of the string before its address.
//
//go:noinline
func Backwards(n int) int { return Rev("%(rev)s", Square(n)) }

//go:noinline
func Colours(i int) string {
	x := []string{"red", "green", "blue"}
	return x[i%%3]
}

func init() {
	println(Greet(1), IsFruit("x"), Wrap(1), Pick(), Bump(), Backwards(2), Colours(1))
}
'''
WORD_DEFAULTS = dict(greet='a long greeting for the shop', apple='apple', wrap='Box', pick='boxV',
                     rev='reversed')


def words(**changes):
    """Add cart/words.go, functions with string literals, type descriptors, an itab and a global,
    with some of them changed."""
    values = dict(WORD_DEFAULTS, **changes)
    return Edit(('words', tuple(sorted(values.items()))),
                lambda files: files.update({'cart/words.go': WORDS % values}))


HELD = '''package cart

import (
	"errors"
	"sync"
)

var ErrA = errors.New("the cart is empty")
var ErrB = errors.New("the cart is full")
var NameA = "a name for the first shelf"
var NameB = "a name for the second shelf"
var LimitA = 42
var LimitB = 7

// Spare and mu have no initial value, so they are in zero-initialised storage.
var Spare int
var mu sync.Mutex

//go:noinline
func Fail() error { return %(err)s }

//go:noinline
func Title() string { return %(name)s }

//go:noinline
func Limit() int { return %(limit)s }

//go:noinline
func Count() int { Spare++; return Spare }

//go:noinline
func Lock() { mu.Lock(); mu.Unlock() }

func init() {
	println(ErrA, ErrB, NameA, NameB, LimitA, LimitB, Fail(), Title(), Limit(), Count())
	Lock()
}
'''
HELD_DEFAULTS = dict(err='ErrA', name='NameA', limit='LimitA')
MOVE_DATA = '''package cart

import "errors"

var aaaErr = errors.New("an error that moves the data")
var aaaName = "a string variable that moves the data"
var aaaCount = 3

func init() { println(aaaErr, aaaName, aaaCount) }
'''


def held(**changes):
    """Add cart/held.go: package variables that are statically initialised (two errors, two
    strings, two integers) or not (an int and a mutex), and functions that use them."""
    values = dict(HELD_DEFAULTS, **changes)
    return Edit(('held', tuple(sorted(values.items()))),
                lambda files: files.update({'cart/held.go': HELD % values}))


def move_data():
    """Initialised variables in a file that sorts first, so that the data of the others moves."""
    return Edit(('move-data',), lambda files: files.update({'cart/aaa.go': MOVE_DATA}))


INITS = '''package cart

// tableA and tableB are set by the package's init code, so they are in zero-initialised storage.
var tableA = map[string]int{}
var tableB = map[string]int{}

// kept is set at run time only.
var kept *int

var quadV = [4]int{11, 22, 33, 44}

var level int%(level)s

func init() {
	tableA["one"] = 1
	tableB["two"] = 2
}

//go:noinline
func Lookup(k string) int { return %(lookup)s[k] }

//go:noinline
func Size() int { return len(tableA) + len(tableB) }

//go:noinline
func Keep(p *int) { kept = p }

//go:noinline
func Quad(i int) int { return %(quad)s[i&3] }

//go:noinline
func Level() int { return level }

func init() { println(Lookup("x"), Size(), Quad(1), Level()); Keep(nil) }
'''
INIT_DEFAULTS = dict(lookup='tableA', quad='[4]int{11, 22, 33, 44}', level=' = 5')
QUAD_VAR = 'quadV'


def inits(**changes):
    """Add cart/inits.go: two maps that the package's init code sets, a pointer set at run time,
    a table that a function reads as a constant literal (read-only data) or as a variable, and
    an integer that is initialised or not."""
    values = dict(INIT_DEFAULTS, **changes)
    return Edit(('inits', tuple(sorted(values.items()))),
                lambda files: files.update({'cart/inits.go': INITS % values}))


CONSTS = '''package cart

// Tagged has a string field that SetTag sets to a constant, so the length of the string is stored
// into the struct and not passed beside the address in an argument register.
type Tagged struct {
	Tag  string
	Note string
}

const ModeA = "the left side of the shop"
const ModeB = "the right side of the shop"

//go:noinline
func SetTag(l *Tagged) { l.Tag = "%(tag)s" }

//go:noinline
func Scale(x float64) float64 { return x * %(rate)s }

//go:noinline
func Mode() any { return %(mode)s }

// Kind has a switch dense enough for the compiler to use a jump table.
//
//go:noinline
func Kind(n int) int {
	switch n {
	case 0:
		return n + 101
	case 1:
		return n * 7
	case 2:
		return n - 33
	case 3:
		return n << 3
	case 4:
		return n ^ 0x55
	case 5:
		return n | 0x100
	case 6:
		return n * 13
	case 7:
		return n + 999
	case 8:
		return n * n
	case 9:
		return 77 - n
	}
	return 0
}

func init() {
	l := &Tagged{}
	SetTag(l)
	println(l.Tag, Scale(3), Mode(), Kind(4))
}
'''
CONST_DEFAULTS = dict(tag='a', rate='1.25', mode='ModeA')


def consts(**changes):
    """Add cart/consts.go: functions that use constants that the compiler puts in read-only data
    (a one-letter string stored into a struct field, a float, a constant boxed in an interface
    value) and a switch compiled to a jump table."""
    values = dict(CONST_DEFAULTS, **changes)
    return Edit(('consts', tuple(sorted(values.items()))),
                lambda files: files.update({'cart/consts.go': CONSTS % values}))


CRATES = '''package cart

// Crate is large enough that the compiler copies a literal of it from a static template with a
// loop: it loads the address of the template into rax and the number of 64 byte blocks into rbx,
// which looks like a string passed in registers.
type Crate struct {
	Label string
	Count int
	Pad   [140]int
	Tail  [8]int
}

// Bay holds a Crate.
type Bay struct {
	N int
	C Crate
}

//go:noinline
func Refill(a, b int, y *Bay) {
	y.C = Crate{Label: "the label of the crate", Count: 7, Tail: [8]int{1, 2}}
	y.N = a + b
}

func init() {
	y := &Bay{}
	Refill(1, 2, y)
	println(y.C.Count)
}
'''


def crates():
    """Add cart/crates.go: a function that copies a large struct literal from a template."""
    return Edit(('crates',), lambda files: files.update({'cart/crates.go': CRATES}))


SIGNS = '''package cart

// Sign has more than four fields that the literal in Hang sets to constants, so the compiler
// builds the literal as a static template in read-only data and copies it.
type Sign struct {
	Name  string
	Note  string
	Width int
	High  int
	Code  string
	Shelf int
	Price int
}

//go:noinline
func Hang(p *Sign) {
	*p = Sign{Name: "the sign over the door", Width: 3, High: 4, Code: "AB", Shelf: 9, Price: 120%(note)s}
}

func init() {
	s := &Sign{}
	Hang(s)
	println(s.Name)
}
'''
EMPTY_NOTE = ', Note: ""'


def signs(note=''):
    """Add cart/signs.go: a function that copies a struct literal from a static template, with
    the field Note left out or, with note=EMPTY_NOTE, set to an explicit empty string, which puts
    the address of an empty string in the template where the other leaves a zero word."""
    return Edit(('signs', note), lambda files: files.update({'cart/signs.go': SIGNS % {
        'note': note}}))


def shift_data():
    """A function with strings of its own, so the data of the others moves."""
    return add_function('func Spare() { println("spare words that move the read-only data", '
                        '"and more of them") }')


def shift_short_strings():
    """A function with a short string of its own. The linker sorts string data by length, so
    this moves the short strings, which shift_data, with its one long string, does not."""
    return add_function('func Spare() { println("spare crate", 3) }')


class FakeData:
    """Just enough of a gobin.Binary for the content check: initialised writable data at 0x1000
    (the bytes given, then zeros up to 0x100 bytes) and zero-initialised storage after it, up to
    0x1200."""

    def __init__(self, data):
        self.d = data + bytes(0x100 - len(data))
        self.segments = [(0x1000, 0x100, 0x200, 6)]

    def _off(self, va):
        return va - 0x1000

    def funcs(self):
        return []


class FakeReadOnly:
    """Just enough of a gobin.Binary for the content check of read-only data: code at 0x1000
    (0x100 bytes, of which the function p.g is the first 0x80) and read-only data at 0x2000 (the
    bytes given, then zeros up to 0x100 bytes)."""

    def __init__(self, data):
        self.d = bytes(0x100) + data + bytes(0x100 - len(data))
        self.segments = [(0x1000, 0x100, 0x100, 5), (0x2000, 0x100, 0x100, 4)]

    def _off(self, va):
        return va - 0x1000 if va < 0x2000 else va - 0x2000 + 0x100

    def funcs(self):
        return [gobin.Func('p.g', 0x1000, 0x1080, 'a.go', 1, 0)]


class Stub:
    """Just enough of a gobin.Binary to hold one function, p.g."""

    def __init__(self, code, lines, tree):
        self.fn, self.code_bytes, self.line_table, self.tree = gobin.Func(
            'p.g', 0x1000, 0x1000 + len(code), 'a.go', 1, 0), code, lines, tree

    def funcs(self):
        return [self.fn]

    def code(self, func):
        return self.code_bytes

    def lines(self, func):
        return self.line_table

    def inltree(self, func):
        return self.tree


class Comparator(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not shutil.which('go'):
            raise unittest.SkipTest('go is not on the PATH')
        if not shutil.which('objdump'):
            raise unittest.SkipTest('objdump is not on the PATH')
        cls.tmp = tempfile.mkdtemp(prefix='gocmpx-test-')
        cls.built, cls.counter = {}, itertools.count()
        cls.internal = cls.build(ORIGINAL)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    @classmethod
    def build(cls, edits, ldflags='', cgo='0', cc=None, tag='internal'):
        """Build the fixture with the edits (functions on a {path: text} dict) applied."""
        key = (tuple(e.key for e in edits), ldflags, cgo, tag)
        if key in cls.built:
            return cls.built[key]
        n = next(cls.counter)
        src = os.path.join(cls.tmp, 'src%d' % n)
        shutil.copytree(FIXTURE, src)
        files = {}
        for rel in ('cart/cart.go', 'cmd/till/main.go'):
            with open(os.path.join(src, rel)) as f:
                files[rel] = f.read()
        for edit in edits:
            edit.fn(files)
        for rel, text in files.items():
            with open(os.path.join(src, rel), 'w') as f:
                f.write(text)
        out = os.path.join(cls.tmp, 'bin%d' % n)
        env = go_env(CGO_ENABLED=cgo)
        if cc:
            env['CC'] = cc
        cmd = ['go', 'build', '-trimpath', '-buildvcs=false', '-o', out]
        if ldflags:
            cmd.append('-ldflags=' + ldflags)
        cmd.append('./cmd/till')
        r = subprocess.run(cmd, cwd=src, env=env, capture_output=True, text=True)
        if r.returncode != 0:
            raise RuntimeError('go build failed:\n' + r.stdout + r.stderr)
        cls.built[key] = out
        return out

    def between(self, ref, cand, name=TOTAL):
        return gocmpx.compare(gobin.load(ref), gobin.load(cand), name)

    def cmp_edit(self, *edits, name=TOTAL, base=ORIGINAL):
        return self.between(self.build(base), self.build(edits), name)

    # The brief's tests

    def test_same_source_matches(self):
        self.assertEqual(self.cmp_edit().status, 'MATCH')

    def test_moved_function_is_lines(self):
        self.assertEqual(self.cmp_edit(add_blank_line_above('Total')).status, 'LINES')

    def test_renamed_inlined_callee_is_inline(self):   # Review focus 2
        """Same code, same lines, but the inlined call is to another function."""
        r = self.cmp_edit(replace('price', 'cost'))
        self.assertEqual(r.status, 'INLINE', r)
        self.assertIn('shop/cart.price', r.detail)
        self.assertIn('shop/cart.cost', r.detail)

    def test_moved_call_site_is_inline(self):          # Review focus 2
        """Moving the call onto its own line makes the compiler add a nop (so the code differs),
        and any other way of moving it moves the lines too: this case is built from stubs."""
        code, lines = b'\x55\xc3', [(0, 'a.go', 5)]
        ref = Stub(code, lines, [gobin.Inl('p.f', 'a.go', 7, -1, [(0, 1)])])
        cand = Stub(code, lines, [gobin.Inl('p.f', 'a.go', 8, -1, [(0, 1)])])
        r = gocmpx.compare(ref, cand, 'p.g')
        self.assertEqual(r.status, 'INLINE', r)
        self.assertIn('a.go:7', r.detail)
        self.assertIn('a.go:8', r.detail)
        cand = Stub(code, [(0, 'b.go', 5)], cand.tree)
        self.assertEqual(gocmpx.compare(ref, cand, 'p.g').status, 'LINES')
        self.assertEqual(gocmpx.compare(ref, Stub(code, lines, ref.tree), 'p.g').status, 'MATCH')

    def test_changed_constant_is_diff(self):
        r = self.between(self.build((replace('* i.Qty', '* 2'),)),
                         self.build((replace('* i.Qty', '* 3'),)))
        self.assertEqual(r.status, 'DIFF', r)

    def test_padding_is_ignored(self):                 # Review focus 4
        cc = amd64_c_compiler()
        if not cc:
            self.skipTest('no C compiler for linux/amd64 (set CC_LINUX_AMD64)')
        external = self.build(ORIGINAL, ldflags='-linkmode=external', cgo='1', cc=cc,
                              tag='external')
        self.assertEqual(self.between(self.internal, external).status, 'MATCH')

    def test_other_binary_layout_still_matches(self):  # an unrelated function added
        self.assertEqual(self.cmp_edit(add_function('func Spare() {}')).status, 'MATCH')

    # Beyond the brief

    def test_relocated_calls_still_match_when_layout_moves(self):
        b = gobin.load(self.internal)
        moved = gobin.load(self.build((add_function('func Spare() {}'),)))
        self.assertNotEqual(b.func('main.main').entry, moved.func('main.main').entry)
        self.assertNotEqual(b.code(b.func('main.main')), moved.code(moved.func('main.main')))
        self.assertEqual(gocmpx.compare(b, moved, 'main.main').status, 'MATCH')

    def test_call_to_another_function_is_diff(self):
        r = self.between(self.build((call_helper('helperA'),)),
                         self.build((call_helper('helperB'),)))
        self.assertEqual(r.status, 'DIFF', r)
        self.assertIn('shop/cart.helperA+0x0', r.detail)
        self.assertIn('shop/cart.helperB+0x0', r.detail)

    def test_address_of_another_function_is_diff(self):
        ref = self.build((call_helper('helperA', as_value=True),))
        cand = self.build((call_helper('helperB', as_value=True),))
        r = self.between(ref, cand)
        self.assertEqual(r.status, 'DIFF', r)
        self.assertIn('shop/cart.helperA+0x0', r.detail)
        self.assertIn('shop/cart.helperB+0x0', r.detail)

    def test_address_of_the_same_function_matches_when_it_moves(self):
        ref = self.build((call_helper('helperA', as_value=True),))
        cand = self.build((call_helper('helperA', as_value=True), add_function('func Spare() {}')))
        self.assertEqual(self.between(ref, cand).status, 'MATCH')

    def test_call_to_the_same_function_matches_when_it_moves(self):
        ref = self.build((call_helper('helperA'),))
        cand = self.build((call_helper('helperA'), add_function('func Spare() {}')))
        self.assertEqual(self.between(ref, cand).status, 'MATCH')

    def test_missing_function(self):
        """With the only call to Total gone, the linker leaves Total out."""
        r = self.between(self.internal,
                         self.build((replace('cart.Total(items)', 'len(items)', 'cmd/till/main.go'),)))
        self.assertEqual((r.status, r.name), ('MISSING', TOTAL))
        self.assertIn('candidate', r.detail)
        r = self.between(self.build((replace('cart.Total(items)', 'len(items)', 'cmd/till/main.go'),)),
                         self.internal)
        self.assertEqual((r.status, r.name), ('MISSING', TOTAL))
        self.assertIn('reference', r.detail)

    def test_size_differs(self):
        r = self.cmp_edit(replace('total += price(it)', 'total += price(it)\n\t\ttotal += it.Qty'))
        self.assertEqual(r.status, 'SIZE', r)

    def test_compare_many_agrees_with_compare(self):
        a, b = gobin.load(self.internal), gobin.load(self.build((add_function('func Spare() {}'),)))
        names = [TOTAL, 'main.main', 'shop/cart.price', 'no.such.func']
        names = [n for n in names if n in {f.name for f in a.funcs()}]
        many = gocmpx.compare_many(a, b, names)
        self.assertEqual(many, [gocmpx.compare(a, b, n) for n in names])
        self.assertEqual([r.name for r in many], names)

    def test_command_line(self):
        r = subprocess.run([sys.executable, os.path.join(PROFILE, 'tools', 'gocmpx.py'),
                            self.internal, self.internal, r'^shop/cart\.'],
                           capture_output=True, text=True, check=True)
        rows = [l.split('\t') for l in r.stdout.splitlines()]
        self.assertIn(['MATCH', TOTAL, ''], rows)
        self.assertTrue(all(row[0] == 'MATCH' for row in rows))

    # Strings, types and itabs

    def words_pair(self, name, ref=None, cand=None, cand_extra=()):
        a = self.build((words(**(ref or {})),))
        b = self.build((words(**(cand or {})),) + tuple(cand_extra))
        return self.between(a, b, 'shop/cart.' + name)

    def test_string_of_the_same_length_differs(self):
        r = self.words_pair('Greet', cand={'greet': 'a long greeting for the shoe'})
        self.assertEqual(r.status, 'DIFF', r)
        self.assertIn('"a long greeting for the shop"', r.detail)
        self.assertIn('"a long greeting for the shoe"', r.detail)

    def test_equal_strings_match_when_the_data_moves(self):
        a = gobin.load(self.build((words(),)))
        b = gobin.load(self.build((words(), shift_data())))
        for name in ('Greet', 'IsFruit', 'Backwards', 'Colours'):
            f, g = a.func('shop/cart.' + name), b.func('shop/cart.' + name)
            self.assertNotEqual(a.code(f), b.code(g), name)      # the displacements moved
            r = gocmpx.compare(a, b, 'shop/cart.' + name)
            self.assertEqual(r.status, 'MATCH', r)
            self.assertGreater(r.data.content, 0, (name, r.data))
        self.assertEqual(gocmpx.compare(a, b, 'shop/cart.Colours').data.content, 3)

    def test_type_in_an_interface_conversion_differs(self):
        r = self.words_pair('Wrap', cand={'wrap': 'Disc'})
        self.assertEqual(r.status, 'DIFF', r)
        self.assertIn('shop/cart.Box', r.detail)
        self.assertIn('shop/cart.Disc', r.detail)
        r = self.words_pair('Wrap', cand_extra=(shift_data(),))
        self.assertEqual(r.status, 'MATCH', r)
        self.assertGreater(r.data.type, 0, r.data)

    def test_itab_with_another_concrete_type_differs(self):
        r = self.words_pair('Pick', cand={'pick': 'discV'})
        self.assertEqual(r.status, 'DIFF', r)
        self.assertIn('itab', r.detail)
        self.assertIn('shop/cart.Shape', r.detail)
        self.assertIn('shop/cart.Box', r.detail)
        self.assertIn('shop/cart.Disc', r.detail)
        r = self.words_pair('Pick', cand_extra=(shift_data(),))
        self.assertEqual(r.status, 'MATCH', r)
        self.assertEqual((r.data.type, r.data.masked), (1, 1), r.data)   # the global is masked

    def test_short_string_compared_inline_is_code(self):
        self.assertEqual(self.words_pair('IsFruit', cand_extra=(shift_data(),)).status, 'MATCH')
        r = self.words_pair('IsFruit', cand={'apple': 'apply'})
        self.assertEqual(r.status, 'DIFF', r)

    def test_length_loaded_before_the_address(self):
        r = self.words_pair('Backwards', cand={'rev': 'reverse!'})
        self.assertEqual(r.status, 'DIFF', r)
        self.assertIn('"reversed"', r.detail)
        self.assertIn('"reverse!"', r.detail)

    def test_global_stays_masked_when_the_layout_moves(self):
        r = self.words_pair('Bump', cand_extra=(shift_data(),))
        self.assertEqual(r.status, 'MATCH', r)
        self.assertEqual(r.data, gocmpx.Operands(0, 0, 0, 2))

    # What a function refers to: calls, function values, masked globals

    def test_calls_name_called_functions_of_the_reference(self):
        a = gobin.load(self.build((call_helper('helperA'),)))
        b = gobin.load(self.build((call_helper('helperB'),)))
        r = gocmpx.compare(a, b, TOTAL)
        self.assertEqual(r.status, 'DIFF', r)
        self.assertIn('shop/cart.helperA', r.calls)            # the reference's callee
        self.assertNotIn('shop/cart.helperB', r.calls)
        self.assertNotIn(TOTAL, r.calls)                       # never itself
        self.assertEqual(list(r.calls), sorted(set(r.calls)))
        main = gocmpx.compare(a, b, 'main.main')
        self.assertIn(TOTAL, main.calls)

    def test_calls_include_a_function_value(self):
        ref = gobin.load(self.build((call_helper('helperA', as_value=True),)))
        r = gocmpx.compare(ref, ref, TOTAL)
        self.assertEqual(r.status, 'MATCH', r)
        self.assertIn('shop/cart.helperA', r.calls)
        self.assertIn('shop/cart.sink', r.calls)

    def test_calls_of_a_function_missing_from_the_candidate(self):
        gone = self.build((replace('cart.Total(items)', 'len(items)', 'cmd/till/main.go'),))
        r = self.between(self.build((call_helper('helperA'),)), gone)
        self.assertEqual(r.status, 'MISSING')
        self.assertIn('shop/cart.helperA', r.calls)

    def test_pairs_hold_the_masked_operands_of_a_match(self):
        a = gobin.load(self.build((words(),)))
        b = gobin.load(self.build((words(), shift_data())))
        r = gocmpx.compare(a, b, 'shop/cart.Bump')
        self.assertEqual(r.status, 'MATCH', r)
        self.assertEqual(len(r.pairs), 2)                       # Counter, read and written
        self.assertEqual(len({(ra, ca) for _, ra, ca in r.pairs}), 1)
        ra = r.pairs[0][1]
        held = [n for n, (_, va, _, size) in a.sections.items() if va <= ra < va + size and va]
        self.assertIn(held[0], ('.bss', '.noptrbss', '.data', '.noptrdata'))   # a package variable
        self.assertEqual(gocmpx.compare(a, b, 'shop/cart.Greet').pairs, ())   # by content only
        r = self.words_pair('Greet', cand={'greet': 'a long greeting for the shoe'})
        self.assertEqual(r.pairs, ())                          # pairs of MATCH functions only

    def test_command_line_counts_operands(self):
        ref = self.build((words(),))
        r = subprocess.run([sys.executable, os.path.join(PROFILE, 'tools', 'gocmpx.py'),
                            ref, ref, r'^shop/cart\.(Bump|Greet|Pick)$'],
                           capture_output=True, text=True, check=True)
        self.assertEqual(len(r.stdout.splitlines()), 3)
        self.assertIn('data operands of 3 MATCH functions: 2 by content, 1 by type, '
                      '0 by function, 3 masked', r.stderr)
        out = self.diff_cli(ref, ref, 'shop/cart.Pick')
        self.assertIn('data: 0 by content, 1 by type, 0 by function, 1 masked', out[0])

    # What the masked globals hold

    def held_pair(self, name, cand=None, cand_extra=()):
        a = self.build((held(),))
        b = self.build((held(**(cand or {})),) + tuple(cand_extra))
        return self.between(a, b, 'shop/cart.' + name)

    def test_another_error_variable_is_a_content_mismatch(self):
        r = self.held_pair('Fail', cand={'err': 'ErrB'})
        self.assertEqual(r.status, 'MATCH', r)
        self.assertEqual(r.contents, ((0, 'error "the cart is empty"', 'error "the cart is full"'),))

    def test_another_string_variable_is_a_content_mismatch(self):
        r = self.held_pair('Title', cand={'name': 'NameB'})
        self.assertEqual(r.status, 'MATCH', r)
        self.assertEqual(len(r.contents), 1, r.contents)
        self.assertEqual(r.contents[0][1:], ('"a name for the first shelf"',
                                             '"a name for the second shelf"'))

    def test_another_integer_variable_is_a_content_mismatch(self):
        r = self.held_pair('Limit', cand={'limit': 'LimitB'})
        self.assertEqual(r.status, 'MATCH', r)
        self.assertEqual(len(r.contents), 1, r.contents)
        self.assertEqual(r.contents[0][1:], ('int 42', 'int 7'))

    def test_the_same_variables_at_other_addresses_hold_the_same(self):
        for name in ('Fail', 'Title', 'Limit'):
            r = self.held_pair(name, cand_extra=(move_data(),))
            self.assertEqual(r.status, 'MATCH', r)
            self.assertTrue(r.pairs and all(ra != ca for _, ra, ca in r.pairs), r.pairs)
            self.assertEqual((r.contents, r.skipped), ((), 0), name)

    def test_zero_initialised_variables_are_skipped_and_counted(self):
        r = self.held_pair('Count', cand_extra=(move_data(),))
        self.assertEqual(r.status, 'MATCH', r)
        self.assertEqual((r.contents, r.skipped), ((), 1))     # Spare, read and written
        r = self.held_pair('Lock', cand_extra=(move_data(),))
        self.assertEqual(r.status, 'MATCH', r)
        self.assertEqual(r.contents, ())
        self.assertGreaterEqual(r.skipped, 1)

    def test_diff_prints_the_content_mismatch_after_the_rows(self):
        out = self.diff_cli(self.build((held(),)), self.build((held(err='ErrB'),)),
                            'shop/cart.Fail')
        self.assertTrue(out[0].startswith('MATCH\t'), out[0])
        self.assertEqual(out[-1], 'GLOBAL-CONTENT\t+0x0: reference holds error "the cart is '
                                  'empty", candidate holds error "the cart is full"')
        self.assertEqual(sum(l.startswith('GLOBAL-CONTENT') for l in out), 1)

    # Read-only data against a writable variable, and variables set by init code

    def inits_pair(self, name, ref=None, cand=None, cand_extra=()):
        a = self.build((inits(**(ref or {})),))
        b = self.build((inits(**(cand or {})),) + tuple(cand_extra))
        return self.between(a, b, 'shop/cart.' + name)

    def test_read_only_table_against_a_variable_is_a_content_mismatch(self):
        r = self.inits_pair('Quad', cand={'quad': QUAD_VAR})
        self.assertEqual(r.status, 'MATCH', r)
        self.assertEqual([c[1:] for c in r.contents],
                         [('read-only data', 'a writable variable')])
        r = self.inits_pair('Quad', ref={'quad': QUAD_VAR})
        self.assertEqual(r.status, 'MATCH', r)
        self.assertEqual([c[1:] for c in r.contents],
                         [('a writable variable', 'read-only data')])

    def test_the_same_read_only_table_on_both_sides_reports_nothing(self):
        r = self.inits_pair('Quad', cand_extra=(move_data(),))
        self.assertEqual(r.status, 'MATCH', r)
        self.assertEqual((r.contents, r.skipped, r.confirmed), ((), 0, 0))

    # Constants in read-only data on both sides

    def consts_pair(self, name, cand=None, cand_extra=()):
        a = self.build((consts(),))
        b = self.build((consts(**(cand or {})),) + tuple(cand_extra))
        return self.between(a, b, 'shop/cart.' + name)

    def test_one_letter_string_stored_into_a_field_is_a_content_mismatch(self):
        r = self.consts_pair('SetTag', cand={'tag': 'b'})
        self.assertEqual(r.status, 'MATCH', r)                 # the length is not paired
        self.assertEqual(r.data.content, 0, r.data)
        self.assertEqual([c[1:] for c in r.contents],
                         [('read-only data holding bytes 61', 'read-only data holding bytes 62')])

    def test_another_float_constant_is_a_content_mismatch(self):
        r = self.consts_pair('Scale', cand={'rate': '1.75'})
        self.assertEqual(r.status, 'MATCH', r)
        self.assertEqual(r.contents, ((0, 'read-only data holding bytes 000000000000f43f',
                                       'read-only data holding bytes 000000000000fc3f'),))

    def test_another_boxed_constant_is_a_content_mismatch(self):
        r = self.consts_pair('Mode', cand={'mode': 'ModeB'})
        self.assertEqual(r.status, 'MATCH', r)
        self.assertEqual([c[1:] for c in r.contents],
                         [('read-only data holding "the left side of the shop"',
                           'read-only data holding "the right side of the shop"')])

    def test_the_same_constants_at_other_addresses_report_nothing(self):
        for name, skipped in (('SetTag', 1), ('Scale', 0), ('Mode', 0), ('Kind', 0)):
            r = self.consts_pair(name, cand_extra=(shift_data(),))
            self.assertEqual(r.status, 'MATCH', r)
            self.assertEqual((r.contents, r.skipped), ((), skipped), name)   # SetTag: the
            # runtime's write barrier flag, in zero-initialised storage

    def test_a_jump_table_reports_nothing(self):
        """The compiler's jump table holds addresses into the function, so the comparator
        already checks it as a function value: its first entry must be the same offset of the
        same function."""
        r = self.consts_pair('Kind', cand_extra=(shift_data(),))
        self.assertEqual(r.status, 'MATCH', r)
        self.assertEqual((r.data.function, r.data.masked), (1, 0), r.data)
        self.assertEqual((r.contents, r.skipped), ((), 0))

    def test_a_template_copied_by_a_loop_is_not_a_string(self):
        """The address of the template and the loop counter look like a string in rax and rbx,
        but the loop advances rax and counts rbx down, so the pair is not compared as a string.
        The template holds the address of the label, which moves with the data."""
        a = self.build((crates(),))
        b = self.build((crates(), shift_short_strings()))
        r = self.between(a, b, 'shop/cart.Refill')
        self.assertEqual(r.status, 'MATCH', r)
        self.assertEqual(r.data.content, 0, r.data)
        self.assertEqual(r.contents, ())

    # Static templates of struct literals, compared in full

    def test_an_explicit_empty_string_in_a_template_is_a_content_mismatch(self):
        """The template of the literal holds a zero word for the field Note when it is left
        out, and the address of an empty string when it is set to "". Both copy the same number
        of bytes, so the code is equal, and only the word of the template differs."""
        r = self.between(self.build((signs(),)), self.build((signs(EMPTY_NOTE),)), 'shop/cart.Hang')
        self.assertEqual(r.status, 'MATCH', r)
        self.assertEqual([c[1:] for c in r.contents],
                         [('0', 'address of ""', 'template word +0x10')])
        off = r.contents[0][0]
        self.assertEqual(gocmpx.content_text(*r.contents[0]),
                         '+%#x: template word +0x10: reference holds 0, candidate holds address '
                         'of ""' % off)
        r = self.between(self.build((signs(EMPTY_NOTE),)), self.build((signs(),)), 'shop/cart.Hang')
        self.assertEqual([c[1:] for c in r.contents],
                         [('address of ""', '0', 'template word +0x10')])

    def test_equal_templates_report_nothing(self):
        for note in ('', EMPTY_NOTE):
            r = self.between(self.build((signs(note),)), self.build((signs(note),)),
                             'shop/cart.Hang')
            self.assertEqual(r.status, 'MATCH', r)
            self.assertEqual((r.contents, r.skipped), ((), 1), note)   # skipped: the runtime's
            # write barrier flag, in zero-initialised storage

    def test_a_template_whose_string_moves_reports_nothing(self):
        a = gobin.load(self.build((signs(),)))
        b = gobin.load(self.build((signs(), shift_short_strings())))
        r = gocmpx.compare(a, b, 'shop/cart.Hang')
        self.assertEqual(r.status, 'MATCH', r)
        am, bm = gocmpx._memory(a), gocmpx._memory(b)
        templates = [(ra, ca) for _, ra, ca in r.pairs if gocmpx.area_kind(am, ra) == 'ro']
        self.assertTrue(templates, r.pairs)
        for ra, ca in templates:                  # the address of the name has moved
            self.assertNotEqual(am.word(ra), bm.word(ca))
        self.assertEqual((r.contents, r.skipped), ((), 1))

    def test_a_template_is_compared_from_the_copy_that_reads_it(self):
        """Refill copies a template of 1208 bytes with a loop of 18 blocks of 64 bytes and a
        tail; Hang copies one of 80 bytes with a type operand passed to runtime.wbMove."""
        for build, name, size in ((crates(), 'Refill', 1208), (signs(), 'Hang', 80)):
            b = gobin.load(self.build((build,)))
            f = b.func('shop/cart.' + name)
            code = b.code(f)
            ins = gocmpx.decode([code])[0]
            refs = gocmpx.references(code, ins)
            leas = [k for k, i in enumerate(ins) if ('rip', i.off) in refs and
                    i.text.startswith('lea') and
                    gocmpx.area_kind(gocmpx._memory(b), f.entry + refs['rip', i.off]) == 'ro' and
                    gocmpx._data(b).type_name(f.entry + refs['rip', i.off]) is None]
            self.assertEqual(len(leas), 2, name)  # one for the barrier path, one for the other
            sizes = [gocmpx.template_size(ins, k, *gocmpx.copy_context(b, f, ins))
                     for k in leas]
            self.assertEqual(sizes, [size, size], name)

    def test_read_only_data_that_cannot_be_decided_is_skipped_and_counted(self):
        lea = gocmpx.Insn(0, b'', 'lea rcx, [rip + 0x0]')
        xmm = gocmpx.Insn(7, b'', 'movups xmm0, xmmword ptr [rip + 0x0]')
        # a jump table: words that are addresses into p.g, other ones in each binary
        ref = FakeReadOnly(struct.pack('<QQ', 0x1010, 0x1020))
        cand = FakeReadOnly(struct.pack('<QQ', 0x1030, 0x1040))
        self.assertEqual(gocmpx.held_contents(ref, cand, [(0, 0x2000, 0x2000)], [lea]),
                         ((), 1, 0, (0x2000,)))
        # sixteen bytes read whose second word is an address into read-only data
        ref = FakeReadOnly(struct.pack('<QQ', 5, 0x2080))
        cand = FakeReadOnly(struct.pack('<QQ', 5, 0x20c0))
        self.assertEqual(gocmpx.held_contents(ref, cand, [(7, 0x2000, 0x2000)], [xmm])[:2],
                         ((), 1))
        # an address in read-only data against one outside the binary
        self.assertEqual(gocmpx.held_contents(ref, cand, [(0, 0x2000, 0x9000)], [lea])[:2],
                         ((), 1))
        # an operand into the middle of an object or at padding: the bytes there
        ref = FakeReadOnly(b'\1\2\3\4' + bytes(12))
        self.assertEqual(gocmpx.held_contents(ref, ref, [(0, 0x2002, 0x2002),
                                                         (7, 0x2004, 0x2004)], [lea, xmm])[:2],
                         ((), 0))
        cand = FakeReadOnly(b'\1\2\7\4' + bytes(12))
        self.assertEqual(gocmpx.held_contents(ref, cand, [(0, 0x2002, 0x2002)], [lea])[:2],
                         (((0, 'read-only data holding bytes 03',
                            'read-only data holding bytes 07'),), 0))

    def test_initialised_against_zero_storage_is_a_mismatch(self):
        r = self.inits_pair('Level', cand={'level': ''})
        self.assertEqual(r.status, 'MATCH', r)
        self.assertEqual([c[1:] for c in r.contents],
                         [('a writable variable holding int 5', 'a zero-initialised variable')])

    def test_initialised_to_zero_against_zero_storage_is_skipped(self):
        insns = [gocmpx.Insn(0, b'', 'mov rax, qword ptr [rip + 0x0]'),
                 gocmpx.Insn(7, b'', 'lea rax, [rip + 0x0]')]
        for data, want in ((bytes(16), ((), 2)),
                           (b'\5' + bytes(15), (((0, 'a writable variable holding int 5',
                                                  'a zero-initialised variable'),), 1))):
            ref, cand = FakeData(data), FakeData(data)
            got = gocmpx.held_contents(ref, cand, [(0, 0x1000, 0x1180), (7, 0x1008, 0x1188)],
                                       insns)
            self.assertEqual(got[:2], want)

    def test_another_init_set_variable_is_a_content_mismatch(self):
        r = self.inits_pair('Lookup', cand={'lookup': 'tableB'})
        self.assertEqual(r.status, 'MATCH', r)
        self.assertEqual(len(r.contents), 1, r.contents)
        a, b = r.contents[0][1:]
        self.assertRegex(a, r'^the variable set at shop/cart\.init\+0x[0-9a-f]+$')
        self.assertRegex(b, r'^the variable set at shop/cart\.init\+0x[0-9a-f]+$')
        self.assertNotEqual(a, b)
        self.assertEqual(r.confirmed, 0)

    def test_the_same_init_set_variable_is_confirmed(self):
        r = self.inits_pair('Lookup', cand_extra=(move_data(),))
        self.assertEqual(r.status, 'MATCH', r)
        self.assertEqual((r.contents, r.skipped, r.confirmed), ((), 0, 1))
        r = self.inits_pair('Size', cand_extra=(move_data(),))
        self.assertEqual((r.contents, r.skipped, r.confirmed), ((), 0, 2))

    def test_a_variable_set_at_run_time_is_still_skipped(self):
        r = self.inits_pair('Keep', cand_extra=(move_data(),))
        self.assertEqual(r.status, 'MATCH', r)
        self.assertEqual((r.contents, r.confirmed), ((), 0))
        # kept, and the runtime's write barrier flag, which it reads twice
        self.assertEqual(r.skipped, len(r.skipped_at))
        self.assertGreaterEqual(r.skipped, 2)

    def test_init_pairs_come_from_equal_init_functions(self):
        a = gobin.load(self.build((inits(),)))
        b = gobin.load(self.build((inits(lookup='tableB'),)))
        pairs = gocmpx.init_pairs(a, b)
        self.assertIs(gocmpx.init_pairs(a, b), pairs)            # cached per pair of binaries
        r = gocmpx.compare(a, b, 'shop/cart.Size')
        (_, ra1, ca1), (_, ra2, ca2) = [p for p in r.pairs if
                                        gocmpx.area_kind(gocmpx._memory(a), p[1]) == 'zero']
        self.assertEqual(pairs.ref[ra1][0], ca1)
        self.assertEqual(pairs.cand[ca2][0], ra2)
        self.assertTrue(pairs.ref[ra1][1].startswith('shop/cart.init+0x'))

    def test_runtime_variables_are_found_with_and_without_symbols(self):
        ref = gobin.load(self.build((inits(),)))
        for flags in ('', '-s -w'):
            cand = gobin.load(self.build((inits(),), ldflags=flags))
            r = gocmpx.compare(ref, cand, 'shop/cart.Keep')
            found = gocmpx.runtime_addresses(cand, r.skipped_at)
            self.assertEqual(len(found), 1, (flags, r.skipped_at))   # the write barrier flag
            self.assertEqual(len(set(r.skipped_at) - found), 1)      # kept

    # The --diff listing

    def diff_cli(self, ref, cand, name=TOTAL):
        r = subprocess.run([sys.executable, os.path.join(PROFILE, 'tools', 'gocmpx.py'),
                            ref, cand, '--diff', name], capture_output=True, text=True, check=True)
        return r.stdout.splitlines()

    def test_diff_marks_the_differing_row_only(self):
        out = self.diff_cli(self.build((replace('* i.Qty', '* 2'),)),
                            self.build((replace('* i.Qty', '* 3'),)))
        status, name, rest = out[0].split('\t')
        self.assertEqual((status, name), ('DIFF', TOTAL))
        rows = out[2:]
        marked = [r for r in rows if r.startswith('*')]
        self.assertTrue(marked)
        self.assertIn('%d differing rows' % len(marked), rest)
        self.assertLess(len(marked), len(rows))
        same = [r for r in rows if r.startswith('  ')]
        self.assertTrue(same)
        for r in same:                       # unmarked rows hold the same instruction and line
            left, right = r[2:].split(' | ')  # (offsets may differ when lengths changed)
            self.assertEqual(left.strip().split('  ', 1)[1], right.strip().split('  ', 1)[1])
        self.assertIn('cart.go:', rows[0])
        self.assertTrue(any('[shop/cart.price]' in r for r in rows))

    def test_diff_of_a_size_pair_prints_both_sides(self):
        ref = self.build(ORIGINAL)
        cand = self.build((replace('total += price(it)', 'total += price(it)\n\t\ttotal += it.Qty'),))
        a, b = gobin.load(ref), gobin.load(cand)
        summary, rows = gocmpx.diff(a, b, TOTAL)
        self.assertTrue(summary.startswith('SIZE\t' + TOTAL + '\t'))
        rsize = len(gocmpx.trim_padding(a.code(a.func(TOTAL)), gocmpx.decode([a.code(a.func(TOTAL))])[0]))
        self.assertIn('%d bytes / ' % rsize, summary)
        self.assertTrue(any(l is None or r is None for _, l, r in rows))
        self.assertEqual([l.off for _, l, _ in rows if l],
                         sorted(l.off for _, l, _ in rows if l))
        self.assertTrue(all(m == '*' for m, l, r in rows if l is None or r is None))
        out = self.diff_cli(ref, cand)
        self.assertTrue(out[0].startswith('SIZE'))
        one_sided = [r for r in out[2:] if r.startswith('*') and
                     (r.endswith(' |') or r.split(' | ')[0].strip() == '*')]
        self.assertTrue(one_sided)
        self.assertTrue(any('ret' in r.split(' | ')[0] for r in out[2:]))
        self.assertTrue(any('ret' in r.split(' | ')[1] for r in out[2:] if ' | ' in r))


def insns(*rows):
    """Insns from (offset, text) rows, with a tab after the mnemonic as objdump writes it."""
    return [gocmpx.Insn(off, b'', text.replace(' ', '\t', 1)) for off, text in rows]


class StringLengths(unittest.TestCase):
    """Which lea instructions string_lengths pairs with a length, on hand-made instructions."""

    def test_a_template_copy_loop_is_not_a_string(self):
        """The block of the lea and the mov falls through into the head of a loop that advances
        rax and counts rbx down (the loop Refill compiles to)."""
        code = insns((0xc1, 'lea rax, [rip + 0x100]'),
                     (0xc8, 'mov ebx, 0x13'),
                     (0xcd, 'movups xmm14, xmmword ptr [rax]'),
                     (0xd1, 'movups xmmword ptr [rdx], xmm14'),
                     (0xd5, 'add rax, 0x40'),
                     (0xd9, 'add rdx, 0x40'),
                     (0xdd, 'dec ebx'),
                     (0xdf, 'jne 0xcd'),
                     (0xe1, 'ret'))
        self.assertEqual(gocmpx.string_lengths(code, {0xc1}), {})

    def test_a_string_passed_to_a_call_after_a_jump_target_is_paired(self):
        """The block of the lea and the mov falls through into a jump target, and the next block
        passes the two registers to a call without writing them first."""
        code = insns((0x00, 'test rcx, rcx'),
                     (0x03, 'je 0x14'),
                     (0x05, 'mov rdx, rcx'),
                     (0x08, 'lea rax, [rip + 0x100]'),
                     (0x0f, 'mov ebx, 0x5'),
                     (0x14, 'mov qword ptr [rsp + 0x8], rdx'),
                     (0x19, 'call 0x400'),
                     (0x1e, 'ret'))
        self.assertEqual(gocmpx.string_lengths(code, {0x08}), {0x08: 5})

    def test_a_string_register_overwritten_in_the_next_block_is_still_paired(self):
        """The pair is made at the lea and the mov; a later overwrite of either register from
        another source does not change what the lea loaded."""
        code = insns((0x00, 'je 0x0f'),
                     (0x02, 'lea rax, [rip + 0x100]'),
                     (0x09, 'mov ebx, 0x5'),
                     (0x0f, 'mov rbx, qword ptr [rsp + 0x8]'),
                     (0x14, 'call 0x400'))
        self.assertEqual(gocmpx.string_lengths(code, {0x02}), {0x02: 5})

    def test_a_string_moved_to_other_registers_in_a_merge_block_is_paired(self):
        """Each arm of an if sets a string in rax and rbx. The second falls through into the
        block where the two meet, which moves the string into rdi and rsi and then sets rax and
        rbx to other arguments before the call."""
        code = insns((0x00, 'test rcx, rcx'),
                     (0x03, 'jne 0x13'),
                     (0x05, 'lea rax, [rip + 0x200]'),
                     (0x0c, 'mov ebx, 0x3'),
                     (0x11, 'jmp 0x1f'),
                     (0x13, 'lea rax, [rip + 0x100]'),
                     (0x1a, 'mov ebx, 0x5'),
                     (0x1f, 'mov rdi, rax'),
                     (0x22, 'mov rsi, rbx'),
                     (0x25, 'mov rax, rdx'),
                     (0x28, 'xor ebx, ebx'),
                     (0x2a, 'call 0x400'),
                     (0x2f, 'ret'))
        self.assertEqual(gocmpx.string_lengths(code, {0x05, 0x13}), {0x05: 3, 0x13: 5})

    def test_the_next_block_changing_a_register_by_arithmetic_or_copying_through_it(self):
        """Each of these in the next block drops the pair: arithmetic of a register on itself,
        or a copy that reads memory through the address."""
        for row in ('add rax, 0x40', 'sub rbx, 0x1', 'inc rbx', 'dec ebx',
                    'lea rax, [rax + 0x40]', 'movups xmm14, xmmword ptr [rax]',
                    'movdqu xmm0, xmmword ptr [rax + 0x10]'):
            code = insns((0x00, 'je 0x0e'),
                         (0x02, 'lea rax, [rip + 0x100]'),
                         (0x09, 'mov ebx, 0x5'),
                         (0x0e, row),
                         (0x14, 'call 0x400'))
            self.assertEqual(gocmpx.string_lengths(code, {0x02}), {}, row)
        # once overwritten, the register no longer holds the address, so what follows does
        # not count
        code = insns((0x00, 'je 0x0e'),
                     (0x02, 'lea rax, [rip + 0x100]'),
                     (0x09, 'mov ebx, 0x5'),
                     (0x0e, 'mov rdi, rax'),
                     (0x11, 'mov rax, qword ptr [rsp + 0x8]'),
                     (0x16, 'add rax, 0x8'),
                     (0x1a, 'call 0x400'))
        self.assertEqual(gocmpx.string_lengths(code, {0x02}), {0x02: 5})


class TemplateSizes(unittest.TestCase):
    """How many bytes of a static template the copy after its lea reads, on hand-made
    instructions."""

    LOOP = ((0x00, 'lea rcx, [rip + 0x100]'),
            (0x07, 'mov edx, 0x8'),
            (0x0c, 'movups xmm14, xmmword ptr [rcx]'),
            (0x10, 'movups xmmword ptr [rax], xmm14'),
            (0x14, 'movups xmm14, xmmword ptr [rcx + 0x10]'),
            (0x19, 'movups xmmword ptr [rax + 0x10], xmm14'),
            (0x1e, 'movups xmm14, xmmword ptr [rcx + 0x20]'),
            (0x23, 'movups xmmword ptr [rax + 0x20], xmm14'),
            (0x28, 'movups xmm14, xmmword ptr [rcx + 0x30]'),
            (0x2d, 'movups xmmword ptr [rax + 0x30], xmm14'),
            (0x32, 'add rcx, 0x40'),
            (0x36, 'add rax, 0x40'),
            (0x3a, 'dec edx'),
            (0x3c, 'jne 0xc'),
            (0x3e, 'movups xmm14, xmmword ptr [rcx]'),
            (0x42, 'movups xmmword ptr [rax], xmm14'),
            (0x46, 'movups xmm14, xmmword ptr [rcx + 0x28]'),
            (0x4b, 'movups xmmword ptr [rax + 0x28], xmm14'),
            (0x50, 'ret'))

    def size(self, rows, callee=None, type_size=None):
        return gocmpx.template_size(insns(*rows), 0, callee or (lambda k: None),
                                    type_size or (lambda k: None))

    def test_a_straight_run_of_loads(self):
        rows = [(0x00, 'lea rcx, [rip + 0x100]')]
        for n in range(5):
            rows += [(0x10 + 8 * n, 'movups xmm14, xmmword ptr [rcx + %#x]' % (16 * n)),
                     (0x14 + 8 * n, 'movups xmmword ptr [rax + %#x], xmm14' % (16 * n))]
        rows += [(0x50, 'mov rbx, qword ptr [rcx + 0x50]'), (0x58, 'ret')]
        self.assertEqual(self.size(rows), 0x58)

    def test_a_loop_and_its_tail(self):
        self.assertEqual(self.size(self.LOOP), 8 * 64 + 0x38)

    def test_a_loop_without_a_constant_count_is_undecided(self):
        rows = [r if r[0] != 0x07 else (0x07, 'mov edx, dword ptr [rsp + 0x8]') for r in self.LOOP]
        self.assertEqual(self.size(rows), gocmpx.UNDECIDED)

    def test_rep_movsq(self):
        rows = ((0x00, 'lea rsi, [rip + 0x100]'), (0x07, 'mov ecx, 0x13'),
                (0x0c, 'rep movsq qword ptr es:[rdi], qword ptr [rsi]'), (0x0f, 'ret'))
        self.assertEqual(self.size(rows), 0x13 * 8)
        rows = ((0x00, 'lea rsi, [rip + 0x100]'), (0x07, 'mov rcx, rdx'),
                (0x0c, 'rep movsq qword ptr es:[rdi], qword ptr [rsi]'), (0x0f, 'ret'))
        self.assertEqual(self.size(rows), gocmpx.UNDECIDED)

    def test_calls_that_copy(self):
        def callee(name):
            return lambda k: name if k == 3 else None
        memmove = ((0x00, 'lea rbx, [rip + 0x100]'), (0x07, 'mov ecx, 0x120'),
                   (0x0c, 'mov rax, rdx'), (0x0f, 'call 0x400'), (0x14, 'ret'))
        self.assertEqual(self.size(memmove, callee('runtime.memmove')), 0x120)
        self.assertEqual(self.size(memmove[:1] + ((0x07, 'mov rcx, rsi'),) + memmove[2:],
                                   callee('runtime.memmove')), gocmpx.UNDECIDED)
        typed = ((0x00, 'lea rcx, [rip + 0x100]'), (0x07, 'mov rbx, rdx'),
                 (0x0a, 'lea rax, [rip + 0x200]'), (0x11, 'call 0x400'), (0x16, 'ret'))
        for name in ('runtime.wbMove', 'runtime.typedmemmove'):
            self.assertEqual(self.size(typed, callee(name), lambda k: 0x50 if k == 2 else None),
                             0x50)
            self.assertEqual(self.size(typed, callee(name)), gocmpx.UNDECIDED)
        duff = ((0x00, 'lea rsi, [rip + 0x100]'), (0x07, 'mov rdi, rax'),
                (0x0a, 'nop'), (0x0b, 'call 0x400'), (0x10, 'ret'))
        self.assertEqual(self.size(duff, callee('runtime.duffcopy')), gocmpx.UNDECIDED)
        self.assertIsNone(self.size(typed, callee('p.other')))

    def test_an_address_that_is_not_copied(self):
        stored = ((0x00, 'lea rcx, [rip + 0x100]'), (0x07, 'mov qword ptr [rax], rcx'),
                  (0x0a, 'ret'))
        self.assertIsNone(self.size(stored))
        indexed = ((0x00, 'lea rcx, [rip + 0x100]'), (0x07, 'mov rax, qword ptr [rcx + 8*rax]'),
                   (0x0b, 'ret'))
        self.assertIsNone(self.size(indexed))


class Decoding(unittest.TestCase):
    """The pieces that do not need a Go build."""

    def setUp(self):
        if not shutil.which('objdump'):
            self.skipTest('objdump is not on the PATH')

    def trimmed(self, code):
        (insns,) = gocmpx.decode([code])
        return gocmpx.trim_padding(code, insns)

    def test_padding_is_trimmed_from_the_end_only(self):
        self.assertEqual(self.trimmed(b'\x55\xc3\xcc\x90\xcc\xcc'), b'\x55\xc3')
        self.assertEqual(self.trimmed(b'\xcc\x55\xc3'), b'\xcc\x55\xc3')
        self.assertEqual(self.trimmed(b'\xcc\x90'), b'')
        self.assertEqual(self.trimmed(b'\x55\xc3'), b'\x55\xc3')
        self.assertEqual(self.trimmed(b'\xc3\x66\x90\x0f\x1f\x00'), b'\xc3')

    def test_padding_bytes_inside_an_instruction_are_kept(self):
        self.assertEqual(self.trimmed(bytes.fromhex('b801909090')), bytes.fromhex('b801909090'))

    def stub_status(self, a, b):
        ref, cand = Stub(a, [(0, 'a.go', 5)], []), Stub(b, [(0, 'a.go', 5)], [])
        return gocmpx.compare(ref, cand, 'p.g')

    def test_instructions_ending_in_padding_bytes_are_not_equal(self):
        r = self.stub_status(bytes.fromhex('b801909090'), bytes.fromhex('b801cccccc'))
        self.assertEqual(r.status, 'DIFF', r)
        self.assertEqual(self.stub_status(bytes.fromhex('c3cccc'), bytes.fromhex('c390')).status,
                         'MATCH')

    def test_branch_leaving_in_only_one_is_diff(self):
        leaves, stays = bytes.fromhex('e810000000c3'), bytes.fromhex('e800000000c3')
        for a, b in ((leaves, stays), (stays, leaves)):
            r = self.stub_status(a, b)
            self.assertEqual(r.status, 'DIFF', r)
            self.assertIn('only one', r.detail)

    def test_rip_address_of_code_must_agree(self):
        lea = bytes.fromhex('488d05f9ffffff')                  # lea rax, [rip - 7]: itself
        r = self.stub_status(lea + b'\xc3', bytes.fromhex('488d05faffffff') + b'\xc3')
        self.assertEqual(r.status, 'DIFF', r)
        self.assertIn('p.g+0x0', r.detail)
        self.assertEqual(self.stub_status(lea + b'\xc3', lea + b'\xc3').status, 'MATCH')
        far = bytes.fromhex('488d0500100000') + b'\xc3'        # data far away: masked
        self.assertEqual(self.stub_status(far, bytes.fromhex('488d0500200000') + b'\xc3').status,
                         'MATCH')

    def test_inlined_call_ranges_are_compared(self):
        code, lines = b'\x55\x90\xc3', [(0, 'a.go', 5)]
        ref = Stub(code, lines, [gobin.Inl('p.f', 'a.go', 7, -1, [(0, 1)])])
        cand = Stub(code, lines, [gobin.Inl('p.f', 'a.go', 7, -1, [(0, 2)])])
        r = gocmpx.compare(ref, cand, 'p.g')
        self.assertEqual(r.status, 'INLINE', r)
        self.assertIn('ranges', r.detail)

    def masked(self, code):
        (insns,) = gocmpx.decode([code])
        return gocmpx.masked(code, insns)

    def test_call_out_of_the_function_is_masked(self):
        code = bytes.fromhex('55e8 78563412 c3'.replace(' ', ''))
        self.assertEqual(self.masked(code), bytes.fromhex('55e800000000c3'))

    def test_jump_inside_the_function_is_kept(self):
        code = bytes.fromhex('0f84 01000000 90 c3'.replace(' ', ''))
        self.assertEqual(self.masked(code), code)
        code = bytes.fromhex('eb00' 'e9fbffffff'.replace(' ', ''))
        self.assertEqual(self.masked(code), code)

    def test_conditional_jump_out_of_the_function_is_masked(self):
        code = bytes.fromhex('0f84 00010000 c3'.replace(' ', ''))
        self.assertEqual(self.masked(code), bytes.fromhex('0f8400000000c3'))

    def test_rip_relative_operand_is_masked_and_immediate_kept(self):
        lea = bytes.fromhex('488d05 00100000'.replace(' ', ''))
        cmp_imm = bytes.fromhex('833d f0ffffff 07'.replace(' ', ''))     # cmp dword [rip-0x10], 7
        self.assertEqual(self.masked(lea + cmp_imm + b'\xc3'),
                         bytes.fromhex('488d0500000000' '833d00000000' '07' 'c3'))

    def test_other_immediates_are_kept(self):
        code = bytes.fromhex('b8 78563412 c3'.replace(' ', ''))
        self.assertEqual(self.masked(code), code)

    def test_many_functions_in_one_run(self):
        out = gocmpx.decode([b'\x55\xc3', b'\xc3', b'\x90\x90\xc3'])
        self.assertEqual([[i.text for i in f] for f in out],
                         [['push\trbp', 'ret'], ['ret'], ['nop', 'nop', 'ret']])

    def test_differing_code_is_told_apart_from_relocation(self):
        a = bytes.fromhex('e8 01000000 c3'.replace(' ', ''))
        b = bytes.fromhex('e8 02000000 c3'.replace(' ', ''))
        c = bytes.fromhex('e8 02000000 90'.replace(' ', ''))
        da, db, dc = gocmpx.decode([a, b, c])
        self.assertIsNone(gocmpx._code_difference(a, b, da, db))
        self.assertIn('ret', gocmpx._code_difference(a, c, da, dc))


if __name__ == '__main__':
    unittest.main()
