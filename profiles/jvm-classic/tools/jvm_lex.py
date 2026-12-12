"""Project native debug lines onto source lexemes using an unchanged compiler probe.

Candidate formatting only: callers must compile it and require raw class equality.
Comments are omitted except for a normalized compiler-semantic @deprecated Javadoc marker. Unicode escapes are supported only as single safe character literals; other preprocessing contexts are refused.
"""
import bisect
import re

LEXEME = re.compile(r'''\s+|//[^\r\n]*|/\*[\s\S]*?\*/|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|[A-Za-z_$][\w$]*|0[xX](?:[0-9a-fA-F]+(?:\.[0-9a-fA-F]*)?|\.[0-9a-fA-F]+)[pP][+-]?[0-9]+[fFdD]?|0[xX][0-9a-fA-F]+[lL]?|(?:[0-9]+\.[0-9]*|\.[0-9]+)(?:[eE][+-]?[0-9]+)?[fFdD]?|[0-9]+[eE][+-]?[0-9]+[fFdD]?|[0-9]+[fFdDlL]?|>>>=|>>>|>>=|<<=|==|!=|<=|>=|&&|\|\||\+\+|--|<<|>>|\+=|-=|\*=|/=|%=|&=|\|=|\^=|\.\.\.|[^\s]''')


def tokenize(source):
    tokens = []
    safe_unicode_positions = set()
    consumed = 0
    line = 1
    for match in LEXEME.finditer(source):
        if match.start() != consumed:
            raise ValueError('Unsupported Java lexical input')
        text = match.group()
        if re.fullmatch(r"'\\u+[0-9a-fA-F]{4}'", text) and int(text[-5:-1], 16) not in {10, 13, 34, 39, 92}:
            safe_unicode_positions.add(match.start() + 1)
        if not text.isspace() and not text.startswith(('//', '/*')):
            tokens.append({'text': text, 'line': line, 'start': match.start()})
        consumed = match.end()
        line += text.count('\n')
    if any(m.start() not in safe_unicode_positions for m in re.finditer(r'\\u', source)):
        raise ValueError('Unicode preprocessing outside safe character literals is unsupported')
    if consumed != len(source) or not tokens:
        raise ValueError('Unsupported or empty Java source')
    return tokens


def _deprecated_javadoc_anchors(source, tokens):
    """Return token indexes whose declarations need a semantic Javadoc marker.

    Only a lexical documentation comment with a standalone @deprecated tag is
    supported, and it must be followed by whitespace and a significant token.
    Intervening comments and orphan tags are rejected rather than re-associated.
    """
    anchors = set()
    token_index = 0
    for match in LEXEME.finditer(source):
        text = match.group()
        if text.startswith('/**'):
            body = text[3:-2]
            has_deprecated_tag = re.search(
                r'(?:^|\n)[ \t]*(?:\*[ \t]*)?@deprecated\b', body)
            if has_deprecated_tag and re.search(
                    r'<|\{\s*@', body):
                raise ValueError('Ambiguous markup or literal region in compiler-semantic @deprecated Javadoc')
        else:
            has_deprecated_tag = None
        if has_deprecated_tag:
            while token_index < len(tokens) and tokens[token_index]['start'] < match.end():
                token_index += 1
            if token_index >= len(tokens):
                raise ValueError('Orphan compiler-semantic @deprecated Javadoc')
            token = tokens[token_index]
            if not source[match.end():token['start']].isspace():
                raise ValueError('Ambiguous compiler-semantic @deprecated Javadoc attachment')
            anchors.add(token_index + 1)
    return anchors


def probe_source(source):
    tokens = tokenize(source)
    if len(tokens) > 65535:
        raise ValueError('Token probe exceeds native line range')
    anchors = _deprecated_javadoc_anchors(source, tokens)
    return '\n'.join((('/** @deprecated */ ' if index in anchors else '') + token['text'])
                     for index, token in enumerate(tokens, 1)) + '\n'


def project(source, original, rebuilt):
    tokens = tokenize(source)
    semantic_docs = _deprecated_javadoc_anchors(source, tokens)
    if not original or set(original) != set(rebuilt):
        raise ValueError('Native method inventory differs')
    mapping = {}
    for name, record in original.items():
        actual = rebuilt[name]
        if record['code'] != actual['code']:
            raise ValueError('Native instruction stream differs')
        pcs = sorted(record['lines'])
        for pc, token_line in actual['lines'].items():
            index = bisect.bisect_right(pcs, pc) - 1
            if index < 0:
                raise ValueError('Missing original line interval')
            target = record['lines'][pcs[index]]
            if token_line == 0 and target == 0:
                continue
            if not 1 <= token_line <= len(tokens) or not 1 <= target <= 65535:
                raise ValueError('Invalid native source coordinate')
            if token_line in mapping and mapping[token_line] != target:
                raise ValueError('Conflicting token source coordinates')
            mapping[token_line] = target
    if not mapping:
        raise ValueError('No native line anchors')
    anchors = sorted(mapping)
    emitted = []
    current = 1
    depth = 0
    for number, token in enumerate(tokens, 1):
        target = mapping.get(number)
        if target is None:
            next_index = bisect.bisect_right(anchors, number)
            limit = mapping[anchors[next_index]] if next_index < len(anchors) else 65535
            # Keep original non-empty line breaks whenever the next hard anchor permits.
            wants_break = number > 1 and token['line'] != tokens[number - 2]['line']
            if next_index < len(anchors) and token['line'] == tokens[anchors[next_index] - 1]['line']:
                target = limit
            else:
                target = current + int(wants_break and current < limit)
        if target < current:
            raise ValueError('Non-monotone token source coordinates')
        if target > current:
            emitted.append('\n' * (target - current))
            emitted.append('    ' * max(0, depth - int(token['text'] == '}')))
        if target == current and number > 1:
            previous = tokens[number - 2]['text']
            controls = {'if', 'for', 'while', 'switch', 'catch', 'synchronized'}
            no_space = token['text'] in {';', ',', ')', ']', '.', '['} or previous in {'(', '[', '.', '@'}
            if token['text'] == '(' and previous not in controls:
                no_space = True
            if not no_space:
                emitted.append(' ')
        if number in semantic_docs:
            emitted.append('/** @deprecated */ ')
        emitted.append(token['text'])
        current = target
        depth += int(token['text'] == '{') - int(token['text'] == '}')
    result = '\n'.join(line.rstrip() for line in ''.join(emitted).splitlines()) + '\n'
    if [t['text'] for t in tokenize(result)] != [t['text'] for t in tokens]:
        raise ValueError('Program lexemes changed')
    return result, mapping

