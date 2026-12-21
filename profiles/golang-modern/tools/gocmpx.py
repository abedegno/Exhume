#!/usr/bin/env python3
"""gocmpx.py: compare one function, or every function matching a regex, of two Go ELF binaries.

    gocmpx.py REF CAND REGEX       one line per function of REF whose name matches REGEX:
                                   STATUS<TAB>name<TAB>detail
    gocmpx.py REF CAND --diff NAME  the instructions of one function in both, side by side

Both binaries are read with gobin.py (Go 1.20 and later, linux/amd64). The status of a function is
the first of these that applies:

    MISSING   the candidate has no function of that name
    SIZE      the code length differs, once trailing int3 and nop padding is removed
    DIFF      an instruction differs, or a byte differs outside a relocated field
    LINES     the code is equal, a file or line of the line table differs
    INLINE    code and lines are equal, an inlined call's callee or call-site line differs
    MATCH     none of the above

A relocated field is the 4-byte displacement of a call, jmp or conditional jump that leaves the
function, or of a RIP-relative operand: it holds a distance to something else in the binary, and
that moves whenever anything before it is added or removed. So the field is not compared, but the
target of a branch that leaves the function is: it must land at the same offset of a function of
the same name in both binaries, or outside every Go function in both. A RIP-relative operand (a
data operand) is compared in one of four ways, counted per function:

    function  it points into a Go function, or at data whose first word does (a function value):
              it must point at the same offset of a function of the same name
    type      it points at a runtime type descriptor: the types must have the same name (a named
              type with its import path, as example.com/p.T); or at an itab: the interface and
              the concrete type must have the same names
    content   it is a lea of the address of string bytes whose length is an immediate paired
              with it in the same basic block (see string_lengths): the bytes over that length
              must be equal
    masked    anything else (globals, jump tables, other static data, a string whose length is
              not paired): not compared

The pairing of a length with an address is found in the reference and applied at the same
offset of the candidate (the instructions are equal by then), and only the two ways Go passes a
string are accepted, so that equal sources never give a DIFF. A string compared inline against
immediates is code and compared as such. A data difference is a DIFF whose detail holds both
strings or names.

The command prints one line to stderr after the rows: `data operands of N MATCH functions: C by
content, T by type, F by function, M masked`, the totals over the functions that are MATCH, so
that it is known what the MATCH count rests on.

The masked operands of a function whose code is equal (MATCH, LINES, INLINE) are then read for
what their variables hold (see held and held_contents), in each binary on its own, when the
variable lies in initialised writable data: a string (a pointer into read-only data and a length)
by its bytes; an interface value (a type descriptor or itab, and a data pointer), such as a
package variable set to errors.New(...), which Go lays out statically, by the type's name and
then the string the object begins with, or the bytes of a small object whose type holds no
pointer; a function value by the function's name; a pointer to read-only data by eight bytes
there that are not an address; and a plain word by the bytes the instruction reads, when it
reads some (not for a lea). When one side cannot be read so, the kinds of area are compared:
read-only data against a writable variable is a difference, and so is initialised writable data
against zero-initialised storage when the bytes read are not all zero. Two variables in
zero-initialised storage are paired through the init code (see init_pairs): when an init
function has equal code in both binaries and stores to both addresses at the same offset, they
are the same variable (confirmed), and when it pairs either address with another one, that is a
difference. Two operands into read-only data are compared by what they hold (see
held_readonly): when the first word there is an address, by what it points at, read as for a
variable; else by the bytes the instruction reads (one byte for a lea). A lea of read-only data
whose address the code then copies (see template_size) is the address of a static template, and
the bytes the copy reads are compared word by word (see template_differences); a copy whose
length cannot be decided is skipped. Addresses outside the
file, other zero-initialised variables, variables that hold a pointer to writable data or to no
known area, and read-only data that holds an address into code (a jump table) or that cannot be
read so are not compared and are counted as skipped. A difference never changes the status; it
is listed in Result.contents.

--diff prints a summary line (status, sizes, number of differing rows, the data operand counts
when the code was compared, detail), then one row per
instruction after padding is trimmed: offset, instruction text, source file base name and line,
and in brackets the innermost inlined callee, for REF on the left and CAND on the right. A branch
that leaves the function and a RIP-relative operand that points at a Go function or a function
value show the name of their target; other RIP-relative operands show as [rip + data], since data
addresses are not compared. The two sides are aligned by a sequence diff of the instruction text,
so they line up even when the sizes differ. A row is marked `*` when the instructions differ or
one side has none, `~` when they are equal but the source line or inlined callee differs.
After the rows, each content mismatch of the function's masked globals is printed as
`GLOBAL-CONTENT<TAB>+OFF: reference holds X, candidate holds Y`.

As a module: compare(ref, cand, name) returns a Result (status, name, detail, and data, the
Operands counts or None when the code was not compared; calls, the sorted names of the functions
the reference's code calls, jumps to or takes the address of, whatever the status, empty when the
reference lacks the function; pairs, for a MATCH, the (offset, reference address, candidate
address) of each masked data operand, so that a caller can check that the masked addresses
correspond one to one across many functions; contents, the (offset, reference description,
candidate description) of each masked operand whose variable holds something else, with a
fourth field such as 'template word +0x10' for a word of a static template, skipped,
the number of masked operands whose variable could not be read, confirmed, the number paired
through the init code, and skipped_at, the candidate address of each skipped operand, for a
function whose code is equal); runtime_addresses(binary, addresses) tells which addresses are
variables of the runtime package; compare_many(ref, cand, names) returns the
results of many functions and decodes them in as few objdump runs as possible. Every function
is decoded, since equal bytes can still call different functions. The code is written
as the sections of one relocatable ELF file, which objdump (LLVM or GNU) disassembles in a single process, so there is no per-function
process cost.
"""
import bisect
import collections
import difflib
import os
import re
import struct
import subprocess
import sys
import tempfile

import gobin
import gotypes

STATUSES = ('MATCH', 'LINES', 'INLINE', 'DIFF', 'SIZE', 'MISSING')
PADDING = (0xCC, 0x90)                  # int3 and nop, which the linker puts between functions
CHUNK = 1500                            # functions per objdump process
OUTSIDE = 'outside Go code'
# data is the Operands of a function whose code was compared (DIFF from data, LINES, INLINE,
# MATCH), else None; calls the names of the functions the reference's code calls or refers to
# (see called), for every function the reference has; pairs the (offset, reference address,
# candidate address) of each masked data operand of a MATCH function, else ()
# contents the (offset, reference description, candidate description) of each masked operand whose
# variable holds something else in the two binaries, and skipped the number of masked operands
# whose content could not be compared (see held_contents), for a function whose code is equal
# (MATCH, LINES, INLINE), else () and 0; confirmed the number of masked operands whose two
# variables the init code pairs (see init_pairs), and skipped_at the candidate address of each
# skipped operand
Result = collections.namedtuple('Result', 'status name detail data calls pairs contents skipped '
                                'confirmed skipped_at', defaults=(None, (), (), (), 0, 0, ()))
Insn = collections.namedtuple('Insn', 'off raw text')
# how the RIP-relative operands of a function were compared
Operands = collections.namedtuple('Operands', 'content type function masked')
OPERAND_KINDS = ('content', 'type', 'function', 'masked')
SHOWN = 60                              # bytes of a string shown in a detail

RIP_OPERAND = re.compile(r'\[rip(?:\s*([+-])\s*(0x[0-9a-fA-F]+|\d+))?\]')
SECTION = re.compile(r'^Disassembly of section (\S+):')
INSN_LINE = re.compile(r'^\s*([0-9a-f]+):\s+((?:[0-9a-f]{2} )*[0-9a-f]{2})(?:\s*\t\s*(.*))?$')


def is_padding(ins):
    """True for an int3 or a nop, the instructions the linker puts between functions."""
    return ins.raw == b'\xcc' or ins.text.split('\t')[0] in ('int3', 'nop') or ins.raw == b'\x66\x90'


def _padding_count(insns):
    n = 0
    while n < len(insns) and is_padding(insns[-1 - n]):
        n += 1
    return n


def trim_padding(code, insns):
    """The code without the whole int3 and nop instructions that pad it to the next function,
    given its decoded instructions. The cut is always between instructions, so two different
    instructions that happen to end in 0x90 or 0xcc bytes are never shortened alike."""
    keep = len(insns) - _padding_count(insns)
    return code[:insns[keep].off] if keep < len(insns) else code


# Decoding

def _elf_of_sections(codes):
    """A relocatable x86-64 ELF file with one executable section, .t0, .t1 ..., per code."""
    names, offs = b'\0.shstrtab\0', {}
    for i in range(len(codes)):
        offs[i] = len(names)
        names += b'.t%d\0' % i
    body, pos, where = b'', 64, []
    for c in codes:
        where.append(pos + len(body))
        body += c
    names_at = 64 + len(body)
    shoff = (names_at + len(names) + 7) & ~7
    shdrs = [struct.pack('<IIQQQQIIQQ', *([0] * 10))]
    for i, c in enumerate(codes):
        shdrs.append(struct.pack('<IIQQQQIIQQ', offs[i], 1, 6, 0, where[i], len(c), 0, 0, 1, 0))
    shdrs.append(struct.pack('<IIQQQQIIQQ', 1, 3, 0, 0, names_at, len(names), 0, 0, 1, 0))
    ehdr = b'\x7fELF\2\1\1' + b'\0' * 9 + struct.pack('<HHIQQQIHHHHHH', 1, 62, 1, 0, 0, shoff, 0,
                                                       64, 0, 0, 64, len(shdrs), len(shdrs) - 1)
    return ehdr + body + names + b'\0' * (shoff - names_at - len(names)) + b''.join(shdrs)


def _parse_listing(text, n):
    """[[Insn, ...] for each of n sections] from objdump's disassembly of _elf_of_sections."""
    out, cur = [[] for _ in range(n)], None
    for line in text.splitlines():
        m = SECTION.match(line)
        if m:
            cur = out[int(m.group(1)[2:])] if re.fullmatch(r'\.t\d+', m.group(1)) else None
            continue
        m = INSN_LINE.match(line)
        if m is None or cur is None:
            continue
        raw = bytes.fromhex(m.group(2).replace(' ', ''))
        if m.group(3) is None and cur:          # a long instruction continued on the next line
            last = cur[-1]
            cur[-1] = Insn(last.off, last.raw + raw, last.text)
        else:
            cur.append(Insn(int(m.group(1), 16), raw, (m.group(3) or '').strip()))
    return out


def decode(codes):
    """The instructions of each code, as [Insn(offset, bytes, text), ...] per code."""
    out = []
    for start in range(0, len(codes), CHUNK):
        part = codes[start:start + CHUNK]
        fd, path = tempfile.mkstemp(suffix='.o', prefix='gocmpx-')
        try:
            with os.fdopen(fd, 'wb') as f:
                f.write(_elf_of_sections(part))
            r = subprocess.run(['objdump', '-d', '-z', '--x86-asm-syntax=intel', path],
                               capture_output=True, text=True)
        finally:
            os.unlink(path)
        if r.returncode != 0:
            raise RuntimeError('objdump failed: ' + r.stderr.strip())
        out.extend(_parse_listing(r.stdout, len(part)))
    return out


def _branch(ins):
    """(position of the rel32 field, displacement) of a call, jmp or jcc rel32, else None."""
    raw = ins.raw
    if len(raw) == 5 and raw[0] in (0xE8, 0xE9):
        return 1, struct.unpack_from('<i', raw, 1)[0]
    if len(raw) == 6 and raw[0] == 0x0F and 0x80 <= raw[1] <= 0x8F:
        return 2, struct.unpack_from('<i', raw, 2)[0]
    return None


def leaving_branches(code, insns):
    """{offset of the instruction: target offset from the function's entry} of each rel32 branch
    that leaves the function."""
    out = {}
    for ins in insns:
        br = _branch(ins)
        if br:
            target = ins.off + len(ins.raw) + br[1]
            if not 0 <= target < len(code):
                out[ins.off] = target
    return out


def _rip_displacement(ins):
    """The displacement of the RIP-relative operand of an instruction that is not a branch
    rel32, else None."""
    m = RIP_OPERAND.search(ins.text)
    if not m:
        return None
    disp = int(m.group(2), 0) if m.group(2) else 0
    return -disp if m.group(1) == '-' else disp


def references(code, insns):
    """{(kind, offset of the instruction): target offset from the function's entry} of each rel32
    branch that leaves the function ('branch') and each RIP-relative operand ('rip')."""
    out = {}
    for ins in insns:
        end = ins.off + len(ins.raw)
        br = _branch(ins)
        if br:
            if not 0 <= end + br[1] < len(code):
                out['branch', ins.off] = end + br[1]
            continue
        disp = _rip_displacement(ins)
        if disp is not None:
            out['rip', ins.off] = end + disp
    return out


def masked(code, insns):
    """The code with the 4-byte relocated field of each instruction set to zero."""
    out = bytearray(code)
    leaving = references(code, insns)
    for ins in insns:
        br = _branch(ins)
        if br:
            if ('branch', ins.off) in leaving:
                out[ins.off + br[0]:ins.off + br[0] + 4] = bytes(4)
            continue
        disp = _rip_displacement(ins)
        if disp is not None:
            at = ins.raw.find(struct.pack('<i', disp), 1)
            if at >= 0:
                out[ins.off + at:ins.off + at + 4] = bytes(4)
    return bytes(out)


class Resolver:
    """Finds the Go function that contains an address of a binary."""

    def __init__(self, binary):
        self.binary = binary
        funcs = sorted(binary.funcs(), key=lambda f: f.entry)
        self.funcs, self.entries = funcs, [f.entry for f in funcs]

    def where(self, addr):
        """'name+0xoff', or 'outside Go code' when no function contains addr."""
        i = bisect.bisect_right(self.entries, addr) - 1
        if i >= 0 and addr < self.funcs[i].end:
            return '%s+%#x' % (self.funcs[i].name, addr - self.funcs[i].entry)
        return OUTSIDE


    def value_where(self, addr):
        """Like where, but an address in data that holds the address of a Go function (a function
        value, the closure object a func-typed operand points at) counts as that function. A
        function value holds the function's entry, so a word that falls inside a function but not
        at its entry is plain data (a colour, a mask) and counts as outside Go code."""
        here = self.where(addr)
        if here != OUTSIDE:
            return here
        try:
            held = self.where(self.binary._u64(addr))
        except (KeyError, AttributeError, struct.error):
            return OUTSIDE
        if held == OUTSIDE or not held.endswith('+0x0'):
            return OUTSIDE
        return 'value of ' + held


def _resolver(binary):
    r = getattr(binary, '_gocmpx_resolver', None)
    if r is None:
        r = binary._gocmpx_resolver = Resolver(binary)
    return r


# Data operands: string literals, type descriptors and itabs

class Data:
    """Reads the read-only data of a binary that the comparator checks: string bytes, and the
    names of type descriptors and itabs. Go puts all of them between runtime.types and
    runtime.etypes (the module's read-only data), whose bounds the moduledata holds. Names are
    read on demand and cached."""

    def __init__(self, binary):
        self.b = binary
        self.lo = self.hi = 0
        if getattr(binary, '_md', None) is not None:
            try:
                self.lo = binary._md_word(gotypes.MD_TYPES)
                self.hi = binary._md_word(gotypes.MD_ETYPES)
            except (KeyError, struct.error):
                self.lo = self.hi = 0
        # a gotypes reader that parses single descriptors without loading them all
        self.types = gotypes.Types.__new__(gotypes.Types)
        self.types.b, self.types.base, self.types.end = binary, self.lo, self.hi
        self.types.text, self.types._raw, self.types._types = 0, {}, {}
        self._types, self._layouts = {}, {}

    def readonly(self, va, n=1):
        return self.lo <= va and va + n <= self.hi

    def bytes(self, va, n):
        p = self.b._off(va)
        return bytes(self.b.d[p:p + n])

    def _type(self, va, depth=0):
        """(name, kind) of the type descriptor at va, or None. A named type of a package is
        written with its import path, a pointer to a type as * and the name of that type, any
        other type as the runtime's string for it."""
        if va in self._types:
            return self._types[va]
        got = None
        if self.readonly(va) and self.types._plausible(va):
            try:
                t, _ = self.types._parse(va)
                name = t.str
                if t.named and t.pkgpath:
                    name = '%s.%s' % (t.pkgpath, t.name)
                elif t.kind == gotypes.POINTER and t.elem and depth < 8:
                    inner = self._type(t.elem, depth + 1)
                    if inner:
                        name = '*' + inner[0]
                got = (name, t.kind)
            except (KeyError, struct.error, IndexError):
                got = None
        self._types[va] = got
        return got

    def type_name(self, va):
        got = self._type(va)
        return got and got[0]

    def layout(self, va):
        """(kind, size, pointer bytes, element type address) of the type descriptor at va, or
        None. Pointer bytes is the length of the prefix of a value that can hold pointers; a
        value of a type with none holds no pointer at all."""
        if va in self._layouts:
            return self._layouts[va]
        got = None
        if self._type(va) is not None:
            try:
                t, _ = self.types._parse(va)
                got = (t.kind, t.size, self.b._u64(va + 8), t.elem)
            except (KeyError, struct.error, IndexError):
                got = None
        self._layouts[va] = got
        return got

    def itab(self, va):
        """(interface type name, concrete type name) of the itab at va, or None."""
        if not self.readonly(va, 16):
            return None
        inter, typ = struct.unpack('<QQ', self.bytes(va, 16))
        i, t = self._type(inter), self._type(typ)
        if i is None or t is None or i[1] != gotypes.INTERFACE:
            return None
        return i[0], t[0]


def called(binary, func, code, insns):
    """The sorted names of the functions, other than func itself, that func's decoded code calls
    or jumps to (a rel32 branch that leaves it) or refers to by a RIP-relative operand that points
    into a function or at a function value. Only the code is read: a call made by an inlined
    callee counts only when its call instruction is in func's code."""
    res, out = _resolver(binary), set()
    for (kind, _), target in references(code, insns).items():
        addr = func.entry + target
        where = res.where(addr) if kind == 'branch' else res.value_where(addr)
        if where == OUTSIDE:
            continue
        if where.startswith('value of '):
            where = where[len('value of '):]
        name = where.rsplit('+', 1)[0]
        if name != func.name:
            out.add(name)
    return tuple(sorted(out))


def _data(binary):
    d = getattr(binary, '_gocmpx_data', None)
    if d is None:
        d = binary._gocmpx_data = Data(binary)
    return d


def _show(s):
    """A string's bytes, quoted, escaped and cut to SHOWN bytes."""
    text = s[:SHOWN].decode('utf-8', 'replace').encode('unicode_escape').decode('ascii')
    more = '... (%d bytes)' % len(s) if len(s) > SHOWN else ''
    return '"%s"%s' % (text.replace('"', '\\"'), more)


# What a masked global holds. The comparator cannot tell which variable a masked operand names,
# since the two binaries lay their data out differently, but it can read what the variable holds
# when the linker initialised it, and compare that. The type of a variable is not known in a
# stripped binary, so it is read from the words at the address, in each binary on its own.

HELD_STRING = 1 << 20                   # the longest string read from a variable
HELD_BYTES = 64                         # the most bytes of a pointer-free object compared
WIDTHS = {'byte': 1, 'word': 2, 'dword': 4, 'qword': 8, 'xmmword': 16, 'ymmword': 32,
          'zmmword': 64}
ACCESS = re.compile(r'\b(byte|word|dword|qword|xmmword|ymmword|zmmword) ptr \[rip\b', re.I)
# what a variable holds: kind (string, iface, func, int, bytes), the key compared, a short
# description, and its first bytes as they are in the file
Held = collections.namedtuple('Held', 'kind key text raw')
TWO_WORDS = ('string', 'iface')
ERROR_STRING = '*errors.errorString'      # what errors.New returns


def access_size(ins):
    """The number of bytes an instruction reads or writes at its RIP-relative operand, or None
    when it does not access memory there (a lea)."""
    m = ACCESS.search(ins.text)
    return WIDTHS[m.group(1).lower()] if m else None


class Memory:
    """The areas of a binary's address space, from its program headers, read once: code ('code'),
    read-only data ('ro'), initialised writable data ('data'), and the zero-initialised storage
    after it ('zero'), which is not in the file."""

    def __init__(self, binary):
        self.b, areas = binary, []
        for vaddr, filesz, memsz, flags in getattr(binary, 'segments', ()):
            kind = 'code' if flags & 1 else 'data' if flags & 2 else 'ro'
            if filesz:
                areas.append((vaddr, vaddr + filesz, kind))
            if kind == 'data' and memsz > filesz:
                areas.append((vaddr + filesz, vaddr + memsz, 'zero'))
        areas.sort()
        self.areas, self.starts = areas, [a[0] for a in areas]
        self.lo = areas[0][0] if areas else 0
        self.hi = max((a[1] for a in areas), default=0)

    def area(self, va):
        i = bisect.bisect_right(self.starts, va) - 1
        if i >= 0 and va < self.areas[i][1]:
            return self.areas[i][2]
        return None

    def within(self, va, n, kinds):
        """Whether the n bytes at va lie in one area of one of kinds."""
        i = bisect.bisect_right(self.starts, va) - 1
        return i >= 0 and va + max(n, 1) <= self.areas[i][1] and self.areas[i][2] in kinds

    def bytes(self, va, n):
        """The n bytes at va, or None when they are not all in the file."""
        if not self.within(va, n, ('code', 'ro', 'data')):
            return None
        p = self.b._off(va)
        return bytes(self.b.d[p:p + n])

    def word(self, va):
        raw = self.bytes(va, 8)
        return None if raw is None else struct.unpack('<Q', raw)[0]

    def kind(self, w):
        """What a word is, read as an address: 'func' (into a Go function), 'type' (a type
        descriptor), 'itab', 'ro' (other read-only data or code), 'data', 'zero', 'unknown' (in
        the binary's span but in no area) or 'int' (not an address)."""
        if w == 0:
            return 'int'
        k = self.area(w)
        if k is None:
            return 'unknown' if self.lo <= w < self.hi else 'int'
        if k == 'code':
            return 'func' if _resolver(self.b).where(w) != OUTSIDE else 'ro'
        if k == 'ro':
            d = _data(self.b)
            if d.type_name(w) is not None:
                return 'type'
            if d.itab(w) is not None:
                return 'itab'
        return k

    def string(self, p, n):
        """The bytes of the string with pointer p and length n, or None when p is not read-only
        data that holds n bytes."""
        if p is None or n is None or n > HELD_STRING:
            return None
        if p == 0 and n == 0:
            return b''
        if not self.within(p, n, ('ro', 'code')):
            return None
        return self.bytes(p, n) if n else b''


def _memory(binary):
    m = getattr(binary, '_gocmpx_memory', None)
    if m is None:
        m = binary._gocmpx_memory = Memory(binary)
    return m


def _signed(raw):
    return int.from_bytes(raw, 'little', signed=True)


def _pointee(m, tva, w):
    """('s', bytes) or ('b', bytes) for the object that the data word w of an interface value of
    the type at tva points at: its leading string when it begins with one, or all its bytes when
    its type holds no pointer and is small; else None. A pointer-shaped type (eight bytes that
    may hold a pointer) can be stored in the data word itself, so its object is not read."""
    d = _data(m.b)
    top = d.layout(tva)
    if top is None or not w or m.area(w) not in ('data', 'ro', 'code'):
        return None
    kind, size, ptrs, elem = top
    if kind == gotypes.POINTER:
        inner = d.layout(elem) if elem else None
        if inner is None:
            return None
        _, size, ptrs, _ = inner
    elif size == 8 and ptrs:
        return None
    if not ptrs and 0 < size <= HELD_BYTES:
        raw = m.bytes(w, size)
        return None if raw is None else ('b', raw)
    if size >= 16:
        s = m.string(m.word(w), m.word(w + 8))
        if s is not None:
            return ('s', s)
    return None


def held(binary, va, size):
    """A Held for what the variable at va holds, read from its own words, or None when that
    cannot be decided: va is not initialised writable data (zero-initialised storage, read-only
    data, outside the binary), or the variable holds a pointer to writable data or to an unknown
    place, or it is a plain word whose address is only taken (a lea), so its size is unknown.
    size is the operand's access size (None for a lea)."""
    m = _memory(binary)
    if m.area(va) != 'data':
        return None
    if size is not None and size < 8:
        raw = m.bytes(va, size)
        return None if raw is None else Held('int', raw, 'int %d' % _signed(raw), raw)
    w0 = m.word(va)
    if w0 is None:
        return None
    raw, k0 = struct.pack('<Q', w0), m.kind(w0)
    if k0 == 'int':
        return None if size is None else Held('int', raw, 'int %d' % _signed(raw), raw)
    return _held_address(binary, m, va, w0, k0)


def _held_address(binary, m, va, w0, k0):
    """A Held for the value at va whose first word w0 is an address of kind k0 (see
    Memory.kind), or None: an interface value (a type descriptor or itab, then a data pointer),
    a function value, a string (a pointer into read-only data, then a length that fits there),
    or a pointer to eight read-only bytes that are not an address."""
    raw = struct.pack('<Q', w0)
    if k0 in ('type', 'itab'):
        d = _data(binary)
        if k0 == 'type':
            tva, name = w0, d.type_name(w0)
        else:
            tva, name = m.word(w0 + 8), d.itab(w0)[1]
        got = _pointee(m, tva, m.word(va + 8)) if tva else None
        if got is None:
            text = name
        elif got[0] == 's' and name == ERROR_STRING:
            text = 'error ' + _show(got[1])
        else:
            text = '%s %s' % (name, _show(got[1]) if got[0] == 's' else got[1].hex())
        return Held('iface', (name, got), text, raw)
    if k0 == 'func':
        name = _name_of(_resolver(binary).where(w0))
        return Held('func', name, 'func ' + name, raw)
    if k0 == 'ro':
        inner = m.word(w0)
        if inner is not None and m.kind(inner) == 'func':     # a function value
            name = _name_of(_resolver(binary).where(inner))
            return Held('func', name, 'func ' + name, raw)
        s = m.string(w0, m.word(va + 8))
        if s is not None:
            return Held('string', s, _show(s), raw)
        pointee = m.bytes(w0, 8)
        if pointee is not None and m.kind(struct.unpack('<Q', pointee)[0]) == 'int':
            return Held('bytes', pointee, 'pointer to read-only bytes ' + pointee.hex(), raw)
    return None


RO_HOLDS = 'read-only data holding '


def held_readonly(binary, va, size):
    """A Held for what the read-only data at va holds, read from its own words, or None when
    that cannot be decided. size is the operand's access size (None for a lea). When the first
    word there is an address, what it points at is read as held does for a variable (a string by
    its header, an interface value by its type, a function value, eight bytes that are not an
    address); an address into a Go function (a jump table, whose entries differ between builds)
    or into writable data is not decided. Otherwise the size bytes the instruction reads (one
    for a lea, which is the start of an object or of the part of it the operand names) are the
    Held, unless a later word of them is an address. A load narrower than a word (an itab's
    four-byte hash, say) cannot read an address, so its bytes are compared as they are."""
    m = _memory(binary)
    if area_kind(m, va) != 'ro':
        return None
    w0 = m.word(va)
    k0 = 'int' if w0 is None or (size is not None and size < 8) else m.kind(w0)
    if k0 != 'int':
        if k0 not in ('type', 'itab', 'ro'):
            return None
        h = _held_address(binary, m, va, w0, k0)
        return None if h is None else h._replace(text=RO_HOLDS + h.text)
    n = size or 1
    raw = m.bytes(va, n)
    if raw is None:
        return None
    for at in range(8, n - 7, 8):
        if m.kind(struct.unpack_from('<Q', raw, at)[0]) != 'int':
            return None
    return Held('ro-bytes', raw, RO_HOLDS + 'bytes ' + raw.hex(), raw)


# Static templates. Go builds a struct literal with more than four constant elements as a static
# template in read-only data and copies it, so a lea of the template's address is followed by a
# copy that tells how many bytes of it the code reads. The whole template is then compared, word
# by word, and not only its first byte.

UNDECIDED = 'undecided'                 # a copy whose length cannot be decided
TEMPLATE_MAX = 1 << 16                  # the longest template compared
MEMORY = re.compile(r'^(?:(byte|word|dword|qword|xmmword|ymmword|zmmword) ptr )?'
                    r'\[(\w+)(?: ([+-]) (0x[0-9a-f]+|\d+))?\]$', re.I)
LOOP_BRANCH = ('jne', 'jnz')
TYPED_COPIES = ('runtime.wbMove', 'runtime.typedmemmove')   # (type, destination, source)
REP_WIDTHS = {'movsb': 1, 'movsw': 2, 'movsd': 4, 'movsq': 8}
MOVES = ('mov', 'movups', 'movdqu', 'movaps', 'movdqa', 'movq', 'movsd', 'movss', 'movzx',
         'movsx', 'movsxd')                 # the loads a copy reads a template with


def _memory_operand(s):
    """(width or None, base register, displacement) of a memory operand [reg +- k], else None
    (an operand with an index register, a segment or no base)."""
    m = MEMORY.match(s)
    if not m or m.group(2) not in REG:
        return None
    disp = int(m.group(4), 0) if m.group(4) else 0
    return (WIDTHS[m.group(1).lower()] if m.group(1) else None, REG[m.group(2)],
            -disp if m.group(3) == '-' else disp)


def _through(s, reg):
    """Whether the operand s is a memory operand that names the register reg."""
    return '[' in s and any(REG.get(w) == reg for w in re.findall(r'\w+', s[s.index('['):]))


def _ends_block(op):
    return op in ENDS_BLOCK or op.startswith('j')


def _track(state, op, ops, k):
    """Follows the immediates that general registers hold ('imm', {register: value}) and the
    index of the last lea of rip-relative data into rax that rax still holds ('rax'), over the
    instruction k."""
    written = _written(op, ops)
    for r in written:
        state['imm'].pop(r, None)
    if 'rax' in written:
        state['rax'] = None
    if op == 'mov' and len(ops) == 2 and ops[0] in REG and _imm(ops[1]) is not None:
        state['imm'][REG[ops[0]]] = _imm(ops[1])
    elif op == 'xor' and len(ops) == 2 and ops[0] in REG and REG.get(ops[1]) == REG[ops[0]]:
        state['imm'][REG[ops[0]]] = 0
    if op == 'lea' and len(ops) == 2 and REG.get(ops[0]) == 'rax' and RIP_OPERAND.search(ops[1]):
        state['rax'] = k


def _loads_through(op, ops, reg):
    """[(width, displacement)] of the memory operands through reg that the instruction, a move,
    reads, or None when it names reg in a memory operand in another way (a write, an index, an
    unknown width, another instruction). A nop reads nothing, whatever its operand."""
    out = []
    if op == 'nop':
        return out
    for n, s in enumerate(ops):
        if not _through(s, reg):
            continue
        if op not in MOVES or n == 0:
            return None
        mem = _memory_operand(s)
        if mem is None or mem[0] is None or mem[1] != reg:
            return None
        out.append((mem[0], mem[2]))
    return out


def _copy_loop(parsed, head, end, reg, imm):
    """(count, block size) of the loop from the instruction head to the branch back at end, when
    it is the copy loop of Go: loads through reg that cover a block, stores through another
    register, add of the block size to reg and to the other register, and dec of a counter whose
    immediate imm holds. 'other' when the loop does not read through reg, else None."""
    step = counter = None
    reach, adds, reads = 0, [], False
    for k in range(head, end):
        op, ops = parsed[k]
        if op == 'nop':
            continue
        if op == 'add' and len(ops) == 2 and ops[0] in REG and REG[ops[0]] == ops[0]:
            v = _imm(ops[1])
            if v is None:
                return None
            if ops[0] == reg:
                step = v
            else:
                adds.append(v)
            continue
        if op == 'dec' and len(ops) == 1 and ops[0] in REG:
            counter = REG[ops[0]]
            continue
        loads = _loads_through(op, ops, reg)
        if loads is None:
            return None
        if loads:
            reads = True
            reach = max([reach] + [w + d for w, d in loads])
            continue
        if op in MOVES and len(ops) == 2 and '[' in ops[0] and '[' not in ops[1]:
            continue                    # a store through the other register
        return 'other' if not reads and reg not in _written(op, ops) else None
    if not reads and step is None:
        return 'other'
    n = imm.get(counter)
    if step is None or not n or n < 0 or reach != step or any(v != step for v in adds):
        return None
    return n, step


def template_size(insns, i, callee, type_size, parsed=None):
    """The number of bytes of a static template that the code reads after the lea at index i
    of insns loads its address, UNDECIDED when a copy of it is found whose length cannot be
    decided, or None when the address is not copied. callee(k) is the name of the function the
    call at index k reaches, or None; type_size(k) the size of the type descriptor whose
    address the lea at index k loads, or None. These copies are recognised:

    - loads through the register at constant offsets, the highest offset read and its width
      giving the size;
    - Go's copy loop: an immediate count, then a block of loads and stores, an add of the block
      size to both registers, a dec of the count and a jne back; the count times the block
      size, and the loads after the loop added;
    - rep movs with an immediate count in rcx and the address in rsi;
    - a call of runtime.memmove with the address in rbx and an immediate length in rcx, or of
      runtime.wbMove or runtime.typedmemmove with the address in rcx and the address of a type
      descriptor in rax (the type's size).

    A call of runtime.duffcopy with the address in rsi, and any of these whose length is not an
    immediate, is UNDECIDED. The scan follows the fall-through path from the lea and stops at a
    write of the register, a branch or call that is not one of these, or a memory operand that
    names the register with an index."""
    parsed = parsed or [_parsed(x) for x in insns]
    op, ops = parsed[i]
    if op != 'lea' or len(ops) != 2 or ops[0] not in REG or REG[ops[0]] != ops[0]:
        return None
    reg = ops[0]
    back, targets = {}, set()
    for k, (bop, bops) in enumerate(parsed):
        if bop.startswith('j') and bops and IMMEDIATE.match(bops[0]):
            targets.add(int(bops[0], 0))
            back.setdefault(int(bops[0], 0), []).append(k)
    lo = i
    while lo > 0 and insns[lo].off not in targets and not _ends_block(parsed[lo - 1][0]):
        lo -= 1
    state = {'imm': {}, 'rax': None}
    for k in range(lo, i):
        _track(state, parsed[k][0], parsed[k][1], k)
    top, adv, k = 0, 0, i + 1
    while k < len(insns):
        op, ops = parsed[k]
        ends = [e for e in back.get(insns[k].off, ()) if e > k and parsed[e][0] in LOOP_BRANCH]
        if ends:
            got = _copy_loop(parsed, k, ends[0], reg, state['imm'])
            if got == 'other':
                break
            if got is None:
                return UNDECIDED
            adv += got[0] * got[1]
            top = max(top, adv)
            state['imm'].clear()
            k = ends[0] + 1
            continue
        if op == 'call':
            name = callee(k) or ''
            if adv == 0 and reg == 'rcx' and name in TYPED_COPIES:
                n = type_size(state['rax']) if state['rax'] is not None else None
                return max(top, n) if n else UNDECIDED
            if adv == 0 and reg == 'rbx' and name == 'runtime.memmove':
                n = state['imm'].get('rcx')
                return max(top, n) if n else UNDECIDED
            if reg == 'rsi' and name.startswith('runtime.duffcopy'):
                return UNDECIDED
            break
        if op.startswith('rep'):
            words = re.findall(r'movs[bwdq]\b', ' '.join(ops))
            if words and reg == 'rsi' and adv == 0:
                n = state['imm'].get('rcx')
                return max(top, n * REP_WIDTHS[words[0]]) if n else UNDECIDED
            break
        if _ends_block(op):
            break
        loads = _loads_through(op, ops, reg)
        if loads is None:
            break
        for w, d in loads:
            top = max(top, adv + d + w)
        if reg in _written(op, ops):
            break
        _track(state, op, ops, k)
        k += 1
    return top or None


def copy_context(binary, func, insns):
    """(callee, type_size) for template_size, over the decoded instructions insns of func in
    binary: the name of the function a call reaches, with its offset when it is not the entry,
    and the size of the type descriptor a lea loads the address of."""
    res, d = _resolver(binary), _data(binary)

    def callee(k):
        ins = insns[k]
        br = _branch(ins)
        if func is None or br is None:
            return None
        where = res.where(func.entry + ins.off + len(ins.raw) + br[1])
        return None if where == OUTSIDE else _name_of(where)

    def type_size(k):
        ins = insns[k]
        disp = _rip_displacement(ins)
        if func is None or disp is None:
            return None
        got = d.layout(func.entry + ins.off + len(ins.raw) + disp)
        return got[1] if got else None

    return callee, type_size


# one word of a template: kind, the key compared, a short description, the bytes in the file, and
# how many bytes it covers (16 for a string header)
Word = collections.namedtuple('Word', 'kind key text raw step')


def _template_word(binary, m, va, o, n):
    """The Word at offset o of the template of n bytes at va."""
    if o + 8 > n:
        raw, whole = m.bytes(va + o, n - o), m.word(va + o)
        if whole is not None and m.kind(whole) != 'int':
            return Word('part', None, 'part of an address', raw, n - o)
        return Word('int', raw, 'bytes ' + raw.hex(), raw, n - o)
    raw = m.bytes(va + o, 8)
    w = struct.unpack('<Q', raw)[0]
    k = m.kind(w)
    if k == 'int':
        return Word('int', raw, '%d' % _signed(raw), raw, 8)
    if k == 'ro':
        if o + 16 <= n:
            length = m.word(va + o + 8)
            if length is not None and m.kind(length) == 'int':
                s = m.string(w, length)
                if s is not None:
                    return Word('string', s, 'address of ' + _show(s), raw, 16)
        inner = m.word(w)
        if inner is not None and m.kind(inner) == 'func':
            name = _name_of(_resolver(binary).where(inner))
            return Word('func', name, 'address of func ' + name, raw, 8)
        if inner is not None and m.kind(inner) == 'int':
            pointee = struct.pack('<Q', inner)
            return Word('ro', pointee, 'address of read-only bytes ' + pointee.hex(), raw, 8)
        return Word('ro', None, 'address of read-only data', raw, 8)
    if k == 'type':
        name = _data(binary).type_name(w)
        return Word('type', name, 'address of type ' + name, raw, 8)
    if k == 'itab':
        names = _data(binary).itab(w)
        return Word('itab', names, 'address of itab (%s, %s)' % names, raw, 8)
    if k == 'func':
        name = _name_of(_resolver(binary).where(w))
        return Word('func', name, 'address of func ' + name, raw, 8)
    return Word(k, None, 'address of ' + AREA_TEXT.get(k, 'an unknown place'), raw, 8)


def held_template(binary, va, n):
    """A Held of kind 'template' for the n bytes of read-only data at va, whose key is the
    Word at each offset that is a multiple of eight, or None when the n bytes are not all
    read-only data."""
    m = _memory(binary)
    if not 0 < n <= TEMPLATE_MAX or area_kind(m, va) != 'ro' or \
            area_kind(m, va + n - 1) != 'ro' or m.bytes(va, n) is None:
        return None
    words = tuple(_template_word(binary, m, va, o, n) for o in range(0, n, 8))
    return Held('template', words, RO_HOLDS + 'a template of %d bytes' % n, m.bytes(va, n))


def template_differences(a, b):
    """[(offset, reference description, candidate description)] of the words that differ
    between two templates of the same length (Helds of held_template). A word that is an
    address in both is compared by what it points at (a string by its bytes, a type or itab or
    function by its name, other read-only data by eight bytes there), a word that is an address
    in one only is a difference, and other words are compared as bytes."""
    out, o, n = [], 0, len(a.raw)
    while o < n:
        x, y = a.key[o // 8], b.key[o // 8]
        if 'part' in (x.kind, y.kind):     # the first bytes of an address in one of them
            differs = False
        elif x.kind != y.kind:
            differs = x.raw != y.raw
        else:
            differs = x.key is not None and y.key is not None and x.key != y.key
        if differs:
            out.append((o, x.text, y.text))
        o += max(x.step, y.step)
    return out


def _held_differs(a, b):
    """Whether two decided Helds of corresponding variables differ."""
    if a.kind != b.kind:
        # an integer that happens to look like an address in one binary only
        return not ('int' in (a.kind, b.kind) and a.raw == b.raw)
    if a.kind == 'iface':
        (na, ca), (nb, cb) = a.key, b.key
        return na != nb or (ca is not None and cb is not None and ca != cb)
    return a.key != b.key


def area_kind(m, va):
    """The kind of area of the Memory m that va lies in, as the content check tells them apart:
    'ro' (read-only data or code), 'data' (initialised writable data), 'zero' (zero-initialised
    storage), or None (outside every area)."""
    k = m.area(va)
    return 'ro' if k == 'code' else k


AREA_TEXT = {'ro': 'read-only data', 'data': 'a writable variable',
             'zero': 'a zero-initialised variable'}


# Variables that an init function sets. A variable in zero-initialised storage holds nothing to
# compare, but many are set once by the init code of their package (a map built at start-up, a
# compiled regular expression). When an init function has the same code in both binaries, the
# addresses it stores to at the same offset are the same variable.

INIT_FUNC = re.compile(r'\.init(?:\.\d+)?$')
# ref: {reference address: (candidate address, 'name+0xoff' of the first store)}, and cand the
# same from the candidate's side; an address that equal init code pairs with two different
# addresses is left out
InitPairs = collections.namedtuple('InitPairs', 'ref cand')


def _stores(func, code, insns):
    """[(offset, address)] of each instruction of a function that writes to memory through a
    RIP-relative operand."""
    refs, out = references(code, insns), []
    for ins in insns:
        if ('rip', ins.off) not in refs:
            continue
        op, ops = _parsed(ins)
        if ops and RIP_OPERAND.search(ops[0]) and 'ptr' in ops[0] and op not in READS_ONLY:
            out.append((ins.off, func.entry + refs['rip', ins.off]))
    return out


def init_pairs(ref, cand):
    """The InitPairs of two binaries: from every function whose name ends in .init or .init.N
    that both have and whose code is equal (as compare finds it, data operands included), the
    addresses each one stores to at the same offset. Computed from the binaries alone, whatever
    functions a caller compares, and cached per pair of binaries."""
    cache = getattr(ref, '_gocmpx_inits', None)
    if cache is None:
        cache = ref._gocmpx_inits = []
    for other, got in cache:
        if other is cand:
            return got
    rnames, cnames = _by_name(ref), _by_name(cand)
    found = [(rnames[n], cnames[n]) for n in rnames if INIT_FUNC.search(n) and n in cnames]
    codes = [c for rf, cf in found for c in (ref.code(rf), cand.code(cf))]
    decoded = decode(codes) if codes else []
    by_ref, by_cand, bad_ref, bad_cand = {}, {}, set(), set()
    for k, (rf, cf) in enumerate(found):
        rc, cc, rins, cins = codes[2 * k], codes[2 * k + 1], decoded[2 * k], decoded[2 * k + 1]
        rc, cc = trim_padding(rc, rins), trim_padding(cc, cins)
        rins = rins[:len(rins) - _padding_count(rins)]
        cins = cins[:len(cins) - _padding_count(cins)]
        if len(rc) != len(cc) or _code_difference(rc, cc, rins, cins) or \
                _target_difference(ref, cand, rf, cf, rc, cc, rins, cins)[0]:
            continue
        cstores = dict(_stores(cf, cc, cins))
        for off, ra in _stores(rf, rc, rins):
            ca = cstores.get(off)
            if ca is None:
                continue
            where = '%s+%#x' % (rf.name, off)
            if by_ref.setdefault(ra, (ca, where))[0] != ca:
                bad_ref.add(ra)
            if by_cand.setdefault(ca, (ra, '%s+%#x' % (cf.name, off)))[0] != ra:
                bad_cand.add(ca)
    got = InitPairs({a: v for a, v in by_ref.items() if a not in bad_ref},
                    {a: v for a, v in by_cand.items() if a not in bad_cand})
    cache.append((cand, got))
    return got


def _through_init(ref, cand, ra, ca):
    """'confirmed', (reference description, candidate description) of a mismatch, or None when
    the init code pairs neither address, for two addresses in zero-initialised storage."""
    pairs = init_pairs(ref, cand)
    r, c = pairs.ref.get(ra), pairs.cand.get(ca)
    if r is None and c is None:
        return None
    if r is not None and r[0] == ca:
        return 'confirmed'
    if r is None and c[0] == ra:            # left out from the reference's side only
        return None
    set_at = 'the variable set at %s'
    return (set_at % r[1] if r else 'another variable', set_at % c[1] if c else 'another variable')


def _all_zero(m, va, size):
    """Whether the size bytes at va (eight for an operand whose access size is unknown) are all
    zero, or cannot be read."""
    raw = m.bytes(va, size or 8)
    return raw is None or not any(raw)


def held_contents(ref, cand, pairs, insns, func=None):
    """((offset, reference description, candidate description) of each mismatch, number of
    operands skipped, number confirmed through init, (candidate address of each skipped
    operand)) for the masked data operands pairs, (offset, reference address, candidate
    address), of a function whose decoded instructions are insns (the reference's function
    func, when given, names the functions its calls reach). Each distinct pair of
    addresses is compared once, at its first offset. An operand eight bytes into a string or an
    interface value whose first word another operand of the function names is part of it and is
    not compared again.

    When held cannot decide one side, the kinds of area are compared: read-only data against a
    writable variable is a mismatch, and so is initialised writable data against
    zero-initialised storage when the initialised bytes the operand reads are not all zero (a
    variable initialised to zero may be put in either). Two operands into read-only data are
    compared by what they hold (see held_readonly), and counted as skipped when that cannot be
    decided on either side. A lea of read-only data whose address the code then copies (see
    template_size) is the address of a static template: the bytes the copy reads are compared
    word by word (see template_differences), and each word that differs is a mismatch of four
    fields, the last one naming the word, as 'template word +0x10'; when the length of the copy
    cannot be decided, the operand is skipped. Two in zero-initialised storage are confirmed, or
    a mismatch, when the init code pairs them (see init_pairs). Any other operand that cannot be
    decided is counted as skipped."""
    sizes = {i.off: i for i in insns}
    index = {i.off: k for k, i in enumerate(insns)}
    first = {}
    for off, ra, ca in pairs:
        first.setdefault((ra, ca), off)
    got, width, context, parsed = {}, {}, None, None
    rm, cm = _memory(ref), _memory(cand)
    for (ra, ca), off in first.items():
        width[ra, ca] = size = access_size(sizes[off]) if off in sizes else None
        if area_kind(rm, ra) == area_kind(cm, ca) == 'ro':
            n = None
            if size is None and off in index:
                if context is None:
                    context = copy_context(ref, func, insns)
                    parsed = [_parsed(x) for x in insns]
                n = template_size(insns, index[off], *context, parsed=parsed)
            if n == UNDECIDED or (n and n > TEMPLATE_MAX):
                got[ra, ca] = (None, None)
            elif n:
                got[ra, ca] = (held_template(ref, ra, n), held_template(cand, ca, n))
            else:
                got[ra, ca] = (held_readonly(ref, ra, size), held_readonly(cand, ca, size))
        else:
            got[ra, ca] = (held(ref, ra, size), held(cand, ca, size))
    out, skipped_at, confirmed = [], [], 0
    for (ra, ca), off in sorted(first.items(), key=lambda x: x[1]):
        hr, hc = got[ra, ca]
        outer = got.get((ra - 8, ca - 8))
        if outer and all(h is not None and h.kind in TWO_WORDS for h in outer):
            continue
        if hr is not None and hc is not None and hr.kind == hc.kind == 'template':
            for o, a, b in template_differences(hr, hc):
                out.append((off, a, b, 'template word %+#x' % o))
            continue
        if hr is not None and hc is not None:
            if _held_differs(hr, hc):
                out.append((off, hr.text, hc.text))
            continue
        ka, kc = area_kind(rm, ra), area_kind(cm, ca)
        if ka is not None and kc is not None and ka != kc:
            if {ka, kc} == {'data', 'zero'}:
                m, va = (rm, ra) if ka == 'data' else (cm, ca)
                if _all_zero(m, va, width[ra, ca]):
                    skipped_at.append(ca)
                    continue
            texts = []
            for k, h in ((ka, hr), (kc, hc)):
                texts.append(AREA_TEXT[k] + (' holding ' + h.text if h is not None and
                                             'zero' in (ka, kc) else ''))
            out.append((off,) + tuple(texts))
            continue
        if ka == kc == 'zero':
            init = _through_init(ref, cand, ra, ca)
            if init == 'confirmed':
                confirmed += 1
                continue
            if init is not None:
                out.append((off,) + init)
                continue
        skipped_at.append(ca)
    return tuple(out), len(skipped_at), confirmed, tuple(skipped_at)


# Which skipped operands are variables of the Go runtime package (the write barrier flag, the
# base address of zero-size objects): every function touches a few of them.

RUNTIME = 'runtime.'


def _runtime_targets(binary):
    """The set of addresses that the RIP-relative operands of the runtime package's functions
    refer to, decoded once per binary."""
    got = getattr(binary, '_gocmpx_runtime', None)
    if got is None:
        funcs = [f for f in _by_name(binary).values() if f.name.startswith(RUNTIME)]
        codes = [binary.code(f) for f in funcs]
        got = set()
        for f, code, insns in zip(funcs, codes, decode(codes) if codes else []):
            got.update(f.entry + t for (kind, _), t in references(code, insns).items()
                       if kind == 'rip')
        binary._gocmpx_runtime = got
    return got


def runtime_addresses(binary, addrs):
    """The set of those of addrs that are variables of the runtime package of binary: by the
    symbol table, the data object that contains the address is named runtime.*; in a stripped
    binary, a function of the runtime package refers to the same address."""
    addrs = set(addrs)
    if not addrs:
        return set()
    syms = binary.data_symbols() if hasattr(binary, 'data_symbols') else []
    if not syms:
        return addrs & _runtime_targets(binary)
    starts, out = [s[0] for s in syms], set()
    for a in addrs:
        i = bisect.bisect_right(starts, a) - 1      # the largest of those at one address
        if i >= 0 and a < syms[i][0] + max(syms[i][1], 1) and syms[i][2].startswith(RUNTIME):
            out.add(a)
    return out


# Pairing a string's address with its length. The pairing is found in the reference only: the
# function's instructions are equal in both by the time data is compared, so the same length
# belongs to the operand at the same offset of the candidate.

REG_NAMES = [('rax', 'eax', 'ax', 'al', 'ah'), ('rbx', 'ebx', 'bx', 'bl', 'bh'),
             ('rcx', 'ecx', 'cx', 'cl', 'ch'), ('rdx', 'edx', 'dx', 'dl', 'dh'),
             ('rsi', 'esi', 'si', 'sil'), ('rdi', 'edi', 'di', 'dil'),
             ('rbp', 'ebp', 'bp', 'bpl'), ('rsp', 'esp', 'sp', 'spl')] + \
            [('r%d' % n, 'r%dd' % n, 'r%dw' % n, 'r%db' % n) for n in range(8, 16)]
REG = {alias: names[0] for names in REG_NAMES for alias in names}
ABI_REGS = ('rax', 'rbx', 'rcx', 'rdi', 'rsi', 'r8', 'r9', 'r10', 'r11')   # Go's integer arguments
ALL = frozenset(REG.values())
IMMEDIATE = re.compile(r'^(0x[0-9a-f]+|\d+)$')
QWORD_AT = re.compile(r'^qword ptr \[(\w+)(?: ([+-]) (0x[0-9a-f]+|\d+))?\]$')
READS_ONLY = {'cmp', 'test', 'push', 'bt', 'ucomisd', 'ucomiss', 'comisd', 'comiss', 'nop'}
WRITES_MANY = {'mul', 'div', 'idiv', 'cqo', 'cdq', 'cwd', 'cdqe', 'cwde', 'xchg', 'xadd',
               'cmpxchg', 'syscall', 'rdtsc', 'cpuid', 'call', 'lock', 'movsb', 'movsw', 'movsq',
               'stosb', 'stosw', 'stosd', 'stosq', 'lodsb', 'lodsq', 'scasb'}
ENDS_BLOCK = {'call', 'ret', 'ud2', 'int3', 'hlt'}
MAX_STRING = 1 << 24


def _parsed(ins):
    """(mnemonic, [operand, ...]) of an instruction."""
    text = TARGET_NOTE.sub('', ins.text)
    op, _, rest = text.partition('\t')
    rest = re.sub(r'\s+', ' ', rest).strip()
    return op.strip(), [o.strip() for o in rest.split(',')] if rest else []


def _written(op, ops):
    """The general registers (by their 64-bit names) an instruction may write."""
    if op in READS_ONLY:
        return frozenset()
    if op in WRITES_MANY or op.startswith('rep') or (op == 'imul' and len(ops) == 1):
        return ALL
    if ops and ops[0] in REG:
        return frozenset((REG[ops[0]],))
    return frozenset()


def _imm(s):
    return int(s, 0) if IMMEDIATE.match(s) else None


def _qword_at(s):
    """(base register, offset) of a qword memory operand [reg +- off], else None."""
    m = QWORD_AT.match(s)
    if not m or m.group(1) not in REG:
        return None
    off = int(m.group(3), 0) if m.group(3) else 0
    return REG[m.group(1)], -off if m.group(2) == '-' else off


COPY_LOADS = ('movups', 'movdqu')


def _advanced(parsed, ks, reg, partner):
    """Whether the instructions at the indexes ks, in order, use reg and partner as Go's copy
    loop uses the address of a static template and its count: while a register still holds the
    value it had before them, an add, sub, inc or dec of it, a lea into it from an address that
    names it, or a movups or movdqu that reads memory through reg. A plain overwrite of a
    register from another source ends the value it held, and what follows does not count for
    it. An instruction that writes many registers at once counts while either holds its
    value."""
    live = {reg, partner}
    for k in ks:
        op, ops = parsed[k]
        if op in COPY_LOADS and reg in live and len(ops) == 2 and _through(ops[1], reg):
            return True
        target = REG.get(ops[0]) if ops else None
        if target in live:
            if op in ('add', 'sub', 'inc', 'dec'):
                return True
            if op == 'lea' and len(ops) == 2 and _through(ops[1], target):
                return True
        written = _written(op, ops)
        if written is ALL and live:
            return True
        live -= written
    return False


def string_lengths(insns, leas):
    """{offset: length} for those of the lea instructions at the offsets leas (each loading an
    address with a RIP-relative operand) whose address is paired with a length given as an
    immediate in the same basic block, in one of two ways:

    - in registers, as Go passes and returns a string: the address in one argument register
      and a `mov` of the immediate into the next one (rax and rbx, rbx and rcx, ...; also the
      operands of runtime.memequal), before or after the lea, with no other write to either
      register from the first of the two to the end of the block. When the block falls
      through into the next one, the pair is also dropped when the next block, before its
      first call, jump or other instruction that ends a block, changes either register by
      arithmetic on itself (add, sub, inc, dec, or a lea from an address that names it) or
      reads memory through the address register with movups or movdqu, while the register
      still holds its value (see _advanced). Go copies a large struct literal from a static
      template with a loop that starts in the next block: the address of the template and the
      count of the loop look like a string in two registers, but the loop advances one and
      counts the other down. A plain overwrite of either register in the next block keeps the
      pair, since the pair is made at the lea and the overwrite does not change what it
      loaded;
    - in memory, as Go stores a string header: the address stored to [base+off] (the first
      store of the register after the lea, which is not written in between) and the only store
      of an immediate to [base+off+8] in the block, with no write of base between the stores.

    A pairing found this way that is wrong could pass a length longer than the data at the
    address, so lengths are not guessed in any other case."""
    parsed = [_parsed(i) for i in insns]
    targets = set()
    for op, ops in parsed:
        if op.startswith('j') and ops and IMMEDIATE.match(ops[0]):
            targets.add(int(ops[0], 0))
    block, blocks = 0, []
    for k, ins in enumerate(insns):
        if k and (ins.off in targets or parsed[k - 1][0] in ENDS_BLOCK or
                  parsed[k - 1][0].startswith('j')):
            block += 1
        blocks.append(block)
    ends = {}
    for k, b in enumerate(blocks):
        ends[b] = k
    starts = {}
    for k, b in reversed(list(enumerate(blocks))):
        starts[b] = k
    writes = [_written(op, ops) for op, ops in parsed]
    out = {}
    for i, ins in enumerate(insns):
        if ins.off not in leas:
            continue
        op, ops = parsed[i]
        if op != 'lea' or len(ops) != 2 or ops[0] not in REG or REG[ops[0]] != ops[0]:
            continue
        reg, b = ops[0], blocks[i]
        lo, hi = starts[b], ends[b]
        last = hi if parsed[hi][0] in ENDS_BLOCK or parsed[hi][0].startswith('j') else hi + 1
        n = None
        if reg in ABI_REGS[:-1]:
            partner = ABI_REGS[ABI_REGS.index(reg) + 1]
            after = []                 # the next block up to its first call or jump, if the
            if last == hi + 1:         # block falls through into it
                for k in range(hi + 1, len(insns)):
                    if blocks[k] != b + 1 or parsed[k][0] in ENDS_BLOCK or \
                            parsed[k][0].startswith('j'):
                        break
                    after.append(k)
            for j in range(lo, last):
                jop, jops = parsed[j]
                if j == i or jop != 'mov' or len(jops) != 2 or REG.get(jops[0]) != partner or \
                        _imm(jops[1]) is None:
                    continue
                if not any(writes[k] & {reg, partner} for k in range(min(i, j) + 1, last)
                           if k not in (i, j)) and not _advanced(parsed, after, reg, partner):
                    n = _imm(jops[1])
                    break
        if n is None:
            for j in range(i + 1, last):
                jop, jops = parsed[j]
                if jop == 'mov' and len(jops) == 2 and jops[1] == reg and _qword_at(jops[0]):
                    base, off = _qword_at(jops[0])
                    found = [k for k in range(lo, last) if k not in (i, j) and
                             parsed[k][0] == 'mov' and len(parsed[k][1]) == 2 and
                             _qword_at(parsed[k][1][0]) == (base, off + 8) and
                             _imm(parsed[k][1][1]) is not None]
                    if len(found) == 1 and not any(
                            base in writes[k] for k in range(min(j, found[0]) + 1,
                                                             max(j, found[0]))):
                        n = _imm(parsed[found[0]][1][1])
                    break
                if reg in writes[j]:
                    break
        if n:
            out[ins.off] = n
    return out


def _target_difference(ref, cand, rf, cf, rc, cc, rins, cins):
    """(None or a description of the first difference, Operands, the (offset, reference address,
    candidate address) of each masked operand). The branches that leave the
    function must go to the same place in both binaries. Of the RIP-relative operands, one that
    points into Go code or at a function value must point at the same function; one that points
    at a type descriptor or an itab at a type or itab of the same names; one that is the address
    of string bytes whose length is known (see string_lengths) at equal bytes. The others are
    masked."""
    rb, cb = references(rc, rins), references(cc, cins)
    rr, cr = _resolver(ref), _resolver(cand)
    rd, cd = _data(ref), _data(cand)
    counts = dict.fromkeys(OPERAND_KINDS, 0)
    found, pairs = [], []
    lengths = None
    for key in sorted(set(rb) | set(cb), key=lambda k: (k[1], k[0])):
        kind, off = key
        if key not in rb or key not in cb:
            if kind == 'branch':
                found.append('+%#x: branch leaves the function in only one of them' % off)
            continue
        if kind == 'branch':
            a, b = rr.where(rf.entry + rb[key]), cr.where(cf.entry + cb[key])
            if a != b:
                found.append('+%#x: branch to %s / %s' % (off, a, b))
            continue
        ra, ca = rf.entry + rb[key], cf.entry + cb[key]
        a, b = rr.value_where(ra), cr.value_where(ca)
        if a != OUTSIDE or b != OUTSIDE:
            counts['function'] += 1
            if a != b:
                found.append('+%#x: address to %s / %s' % (off, a, b))
            continue
        name = rd.type_name(ra)
        if name is not None:
            counts['type'] += 1
            other = cd.type_name(ca)
            if other != name:
                found.append('+%#x: type %s / %s' % (off, name, other or 'not a type'))
            continue
        itab = rd.itab(ra)
        if itab is not None:
            counts['type'] += 1
            other = cd.itab(ca)
            if other != itab:
                found.append('+%#x: itab %s / %s' % (off, '(%s, %s)' % itab,
                                                     '(%s, %s)' % other if other else 'not an itab'))
            continue
        if lengths is None:
            leas = {o for k, o in rb if k == 'rip'}
            lengths = string_lengths(rins, leas) if rd.hi else {}
        n = lengths.get(off)
        if n and n <= MAX_STRING and rd.readonly(ra, n):
            counts['content'] += 1
            sa = rd.bytes(ra, n)
            sb = cd.bytes(ca, n) if cd.readonly(ca, n) else None
            if sa != sb:
                found.append('+%#x: string %s / %s' % (
                    off, _show(sa), _show(sb) if sb is not None else 'not read-only data'))
            continue
        counts['masked'] += 1
        pairs.append((off, ra, ca))
    return (found[0] if found else None), Operands(**counts), tuple(pairs)


def _code_difference(rc, cc, rins, cins):
    """None if the two decoded codes are equal apart from relocated fields, else a description."""
    rm, cm = masked(rc, rins), masked(cc, cins)
    if [(i.off, len(i.raw)) for i in rins] != [(i.off, len(i.raw)) for i in cins]:
        for a, b in zip(rins, cins):
            if (a.off, len(a.raw)) != (b.off, len(b.raw)):
                return '+%#x: %s / %s' % (a.off, a.text, b.text)
        return 'instruction count %d / %d' % (len(rins), len(cins))
    for a, b in zip(rins, cins):
        lo, hi = a.off, a.off + len(a.raw)
        if rm[lo:hi] != cm[lo:hi]:
            return '+%#x: %s / %s' % (a.off, a.text, b.text)
    if rm != cm:
        return 'bytes differ'
    return None


# Comparison

def _first_difference(a, b, show):
    for x, y in zip(a, b):
        if x != y:
            return '%s / %s' % (show(x), show(y))
    return 'count %d / %d' % (len(a), len(b))


def _line_detail(a, b):
    return _first_difference(a, b, lambda r: '+%#x %s:%d' % r)


def _inline_key(i):
    return (i.callee, i.call_file, i.call_line, i.parent, tuple(i.pc_ranges))


def _inline_detail(a, b):
    return _first_difference([_inline_key(i) for i in a], [_inline_key(i) for i in b],
                             lambda k: '%s called at %s:%d, ranges %s' % (k[0], k[1], k[2], list(k[4])))


def _by_name(binary):
    index = getattr(binary, '_gocmpx_names', None)
    if index is None:
        index = {}
        for f in binary.funcs():
            index.setdefault(f.name, f)
        binary._gocmpx_names = index
    return index


def compare_many(ref, cand, names):
    """[Result, ...] for the functions called names. Every function whose size agrees is decoded,
    even if its bytes are equal: equal bytes, even at the same address, can call different
    functions when the two binaries are laid out differently."""
    rnames, cnames = _by_name(ref), _by_name(cand)
    results, found, data = [None] * len(names), [], [None] * len(names)
    calls, pairs, alone = [()] * len(names), [()] * len(names), []
    held_out = [((), 0, 0, ())] * len(names)
    for n, name in enumerate(names):
        rf, cf = rnames.get(name), cnames.get(name)
        if rf is None or cf is None:
            results[n] = Result('MISSING', name, 'not in the %s' % (
                'reference' if rf is None else 'candidate'))
            if rf is not None:
                alone.append((n, rf, ref.code(rf)))
        else:
            found.append((n, rf, cf, ref.code(rf), cand.code(cf)))
    codes = [c for _, _, _, rc, cc in found for c in (rc, cc)] + [rc for _, _, rc in alone]
    decoded = decode(codes) if codes else []
    for k, (n, rf, rc) in enumerate(alone):
        rins = decoded[2 * len(found) + k]
        rc = trim_padding(rc, rins)
        results[n] = results[n]._replace(calls=called(
            ref, rf, rc, rins[:len(rins) - _padding_count(rins)]))
    for k, (n, rf, cf, rc, cc) in enumerate(found):
        rins, cins = decoded[2 * k], decoded[2 * k + 1]
        rc, cc = trim_padding(rc, rins), trim_padding(cc, cins)
        rins, cins = rins[:len(rins) - _padding_count(rins)], cins[:len(cins) - _padding_count(cins)]
        calls[n] = called(ref, rf, rc, rins)
        if len(rc) != len(cc):
            results[n] = Result('SIZE', names[n], '%d / %d bytes' % (len(rc), len(cc)), None,
                                calls[n])
            continue
        why = _code_difference(rc, cc, rins, cins)
        if why:
            results[n] = Result('DIFF', names[n], why, None, calls[n])
            continue
        why, data[n], pairs[n] = _target_difference(ref, cand, rf, cf, rc, cc, rins, cins)
        if why:
            results[n] = Result('DIFF', names[n], why, data[n], calls[n])
        else:
            held_out[n] = held_contents(ref, cand, pairs[n], rins, rf)
    for n, name in enumerate(names):
        if results[n] is not None:
            continue
        rf, cf = rnames[name], cnames[name]
        rl, cl = ref.lines(rf), cand.lines(cf)
        if rl != cl:
            results[n] = Result('LINES', name, _line_detail(rl, cl), data[n], calls[n], (),
                                *held_out[n])
            continue
        ri, ci = ref.inltree(rf), cand.inltree(cf)
        if [_inline_key(i) for i in ri] != [_inline_key(i) for i in ci]:
            results[n] = Result('INLINE', name, _inline_detail(ri, ci), data[n], calls[n], (),
                                *held_out[n])
        else:
            results[n] = Result('MATCH', name, '', data[n], calls[n], pairs[n], *held_out[n])
    return results


def calls_many(binary, names):
    """{name: calls} for the functions of binary called names (the first of each name), where
    calls is what called gives for its code; a name binary does not have is left out. Only this
    binary is read, so the lists of a gate's unscored rows can be refreshed without comparing."""
    index = _by_name(binary)
    funcs = [index[n] for n in dict.fromkeys(names) if n in index]
    codes = [binary.code(f) for f in funcs]
    decoded = decode(codes) if codes else []
    out = {}
    for f, code, ins in zip(funcs, codes, decoded):
        code = trim_padding(code, ins)
        out[f.name] = called(binary, f, code, ins[:len(ins) - _padding_count(ins)])
    return out


def operand_totals(results):
    """(number of MATCH results, Operands summed over them)."""
    match = [r for r in results if r.status == 'MATCH' and r.data is not None]
    return len(match), Operands(*(sum(r.data[k] for r in match) for k in range(4)))


def operand_text(ops):
    return '%d by content, %d by type, %d by function, %d masked' % ops


def compare(ref, cand, name):
    return compare_many(ref, cand, [name])[0]


# Side-by-side listing

TARGET_NOTE = re.compile(r'\s*(?:#.*|<\.t\d+[^>]*>)$')
ROW = collections.namedtuple('Row', 'off text src inl key')


def _name_of(where):
    return where[:-len('+0x0')] if where.endswith('+0x0') else where


def listing(binary, func, code, insns):
    """[Row, ...] of a function's decoded, padding-trimmed instructions: offset, instruction text
    with targets outside the function named, 'file.go:line', innermost inlined callee or '', and a
    key (text and masked bytes) that is equal for instructions the comparator treats as equal."""
    res = _resolver(binary)
    refs = references(code, insns)
    mask = masked(code, insns)
    try:
        lines = binary.lines(func)
    except Exception:
        lines = []
    try:
        tree = binary.inltree(func)
    except Exception:
        tree = []
    starts = [l[0] for l in lines]
    rows = []
    for ins in insns:
        text = TARGET_NOTE.sub('', ins.text)
        if ('branch', ins.off) in refs:
            op = text.split('\t')[0]
            text = '%s\t%s' % (op, _name_of(res.where(func.entry + refs['branch', ins.off])))
        elif ('rip', ins.off) in refs:
            where = res.value_where(func.entry + refs['rip', ins.off])
            text = RIP_OPERAND.sub('[rip + data]' if where == OUTSIDE else
                                   '[rip -> %s]' % _name_of(where), text)
        text = re.sub(r'\s+', ' ', text).strip()
        k = bisect.bisect_right(starts, ins.off) - 1
        src = '%s:%d' % (os.path.basename(lines[k][1]), lines[k][2]) if k >= 0 else ''
        inl = next((i.callee for i in tree if any(a <= ins.off < b for a, b in i.pc_ranges)), '')
        rows.append(ROW(ins.off, text, src, inl, (text, mask[ins.off:ins.off + len(ins.raw)])))
    return rows


def diff(ref, cand, name):
    """(summary line, [(mark, ref Row or None, cand Row or None)]) for one function."""
    return diff_contents(ref, cand, name)[:2]


def diff_contents(ref, cand, name):
    """diff's summary line and rows, and the content mismatches of the function's masked
    globals (Result.contents)."""
    r = compare(ref, cand, name)
    rf, cf = _by_name(ref).get(name), _by_name(cand).get(name)
    sides = []
    for b, f in ((ref, rf), (cand, cf)):
        if f is None:
            sides.append(([], 0))
            continue
        code = b.code(f)
        insns = decode([code])[0]
        code = trim_padding(code, insns)
        insns = insns[:len(insns) - _padding_count(insns)]
        sides.append((listing(b, f, code, insns), len(code)))
    (left, lsize), (right, rsize) = sides
    pairs = []
    sm = difflib.SequenceMatcher(None, [x.text for x in left], [x.text for x in right],
                                 autojunk=False)
    for op, i1, i2, j1, j2 in sm.get_opcodes():
        a, b = left[i1:i2], right[j1:j2]
        for k in range(max(len(a), len(b))):
            pairs.append((a[k] if k < len(a) else None, b[k] if k < len(b) else None))
    rows = []
    for a, b in pairs:
        # the bytes are compared only at the same offset: a branch inside the function that
        # has moved has other bytes for the same target
        if a is None or b is None or a.text != b.text or (a.off == b.off and a.key != b.key):
            mark = '*'
        elif (a.src, a.inl) != (b.src, b.inl):
            mark = '~'
        else:
            mark = ' '
        rows.append((mark, a, b))
    ndiff = sum(m != ' ' for m, _, _ in rows)
    size = lambda f, n: 'missing' if f is None else '%d bytes' % n
    summary = '%s\t%s\t%s / %s; %d differing rows%s%s' % (
        r.status, name, size(rf, lsize), size(cf, rsize), ndiff,
        '; data: ' + operand_text(r.data) if r.data is not None else '',
        '; ' + re.sub(r'\s+', ' ', r.detail) if r.detail and r.status != 'SIZE' else '')
    return summary, rows, r.contents


def content_text(off, a, b, where=None):
    """The text of one content mismatch: +OFF: reference holds A, candidate holds B, with
    where (such as 'template word +0x10') and a colon after the offset when it is given."""
    return '+%#x: %sreference holds %s, candidate holds %s' % (
        off, where + ': ' if where else '', a, b)


def format_diff(summary, rows, contents=()):
    def cell(x):
        if x is None:
            return ''
        return '%#06x  %s  %s%s' % (x.off, x.text, x.src, ' [%s]' % x.inl if x.inl else '')
    width = max([len(cell(a)) for _, a, _ in rows] + [len('reference')])
    out = [summary, '  %s | %s' % ('reference'.ljust(width), 'candidate')]
    for mark, a, b in rows:
        out.append(('%s %s | %s' % (mark, cell(a).ljust(width), cell(b))).rstrip())
    out += ['GLOBAL-CONTENT\t' + content_text(*c) for c in contents]
    return '\n'.join(out)


def main(argv):
    if len(argv) == 5 and argv[3] == '--diff':
        ref, cand = gobin.load(argv[1]), gobin.load(argv[2])
        print(format_diff(*diff_contents(ref, cand, argv[4])))
        return
    if len(argv) != 4:
        sys.exit(__doc__.split('\n\n')[1])
    ref, cand = gobin.load(argv[1]), gobin.load(argv[2])
    pattern = re.compile(argv[3])
    names = list(dict.fromkeys(f.name for f in ref.funcs() if pattern.search(f.name)))
    results = compare_many(ref, cand, names)
    for r in results:
        print('%s\t%s\t%s' % (r.status, r.name, r.detail))
    n, ops = operand_totals(results)
    print('data operands of %d MATCH functions: %s' % (n, operand_text(ops)), file=sys.stderr)


if __name__ == '__main__':
    main(sys.argv)
