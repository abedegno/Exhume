"""Opt-in lexical grouping for complete one-line Java ``for`` headers.

The historical word probe and projector remain unchanged. This adapter only
coalesces selected loop headers in the probe text; token IDs and all reserved
line numbers remain stable for the existing projector.
"""

from jvm_lex import (
    probe_source as _legacy_probe_source,
    tokenize,
)


def _has_for_separators(words, start, end):
    parens = brackets = braces = 0
    semicolons = 0
    colons = []
    for index in range(start + 2, end):
        word = words[index]
        if word == '(':
            parens += 1
        elif word == ')':
            parens -= 1
        elif word == '[':
            brackets += 1
        elif word == ']':
            brackets -= 1
        elif word == '{':
            braces += 1
        elif word == '}':
            braces -= 1
        elif not (parens or brackets or braces):
            if word == ';':
                semicolons += 1
            elif word == ':':
                colons.append(index)
    if semicolons == 2:
        return True
    return (semicolons == 0 and bool(colons) and
            colons[0] > start + 2 and colons[0] < end - 1)


def _headers(tokens):
    words = [token['text'] for token in tokens]
    headers = {}
    for start, word in enumerate(words):
        if word != 'for':
            continue
        token_id = start + 1
        if start + 1 >= len(words) or words[start + 1] != '(':
            headers[token_id] = None
            continue
        depth = 0
        end = None
        for index in range(start + 1, len(words)):
            if words[index] == '(':
                depth += 1
            elif words[index] == ')':
                depth -= 1
                if depth == 0:
                    end = index
                    break
        if end is None:
            headers[token_id] = None
            continue
        headers[token_id] = {
            'start': start,
            'end': end,
            'lines': {tokens[index]['line'] for index in range(start, end + 1)},
            'has_brace': any(words[index] in {'{', '}'} for index in range(start, end + 1)),
            'well_formed': _has_for_separators(words, start, end),
        }
    return headers


def _selected_ids(for_token_ids, headers, tokens):
    if for_token_ids is None:
        return None
    try:
        requested = list(for_token_ids)
    except TypeError as error:
        raise ValueError('for_token_ids must be an iterable of one-based token IDs') from error
    if any(type(token_id) is not int for token_id in requested):
        raise ValueError('for_token_ids must contain integer token IDs')
    for token_id in requested:
        if token_id < 1 or token_id > len(tokens):
            raise ValueError('unknown for token ID: ' + str(token_id))
        if tokens[token_id - 1]['text'] != 'for':
            raise ValueError('Token ID does not identify a for token: ' + str(token_id))
        if token_id not in headers or headers[token_id] is None:
            raise ValueError('unbalanced or malformed for header at token ID: ' + str(token_id))
        if not headers[token_id]['well_formed']:
            raise ValueError('malformed for header at token ID: ' + str(token_id))
    return set(requested)


def _brace_owners(headers):
    owners = []
    for token_id, header in headers.items():
        if header is not None and header['has_brace']:
            owners.append((header['start'], header['end']))
    return owners


def probe_source(source, *, for_token_ids=None):
    """Return the legacy word probe with selected safe for-headers coalesced.

    Token IDs are one-based significant-token indexes. With no explicit IDs,
    only balanced, brace-free headers whose significant tokens occur on one
    physical input line are grouped. Explicit selection fails closed for
    unknown/non-for IDs, malformed delimiter/separator structure, multiline
    headers, and headers containing brace tokens. Brace-owning headers also
    suppress automatic grouping of nested for headers inside them. This lexical
    adapter does not parse Java grammar; callers must compile the result and
    require whole-class byte equality.
    """
    tokens = tokenize(source)
    headers = _headers(tokens)
    requested = _selected_ids(for_token_ids, headers, tokens)
    brace_owners = _brace_owners(headers)
    blocked_by_brace = set()
    for token_id, header in headers.items():
        if header is None:
            continue
        if any(start <= header['start'] <= end for start, end in brace_owners):
            blocked_by_brace.add(token_id)

    if requested is None:
        selected = set()
        for token_id, header in headers.items():
            if header is None or not header['well_formed'] or token_id in blocked_by_brace:
                continue
            if header['has_brace']:
                continue
            if len(header['lines']) == 1:
                selected.add(token_id)
    else:
        selected = requested
        for token_id in selected:
            header = headers[token_id]
            if token_id in blocked_by_brace or header['has_brace']:
                raise ValueError('brace-containing for header is unsupported: ' + str(token_id))
            if not header['well_formed']:
                raise ValueError('malformed for header: ' + str(token_id))
            if len(header['lines']) != 1:
                raise ValueError('Selected for header is multiline: ' + str(token_id))

    probe = _legacy_probe_source(source)
    lines = probe.splitlines()
    if len(lines) != len(tokens):
        raise ValueError('Legacy probe line inventory differs from token inventory')
    for token_id in sorted(selected):
        header = headers[token_id]
        first, last = header['start'], header['end']
        lines[first] = ' '.join(line.strip() for line in lines[first:last + 1])
        for index in range(first + 1, last + 1):
            lines[index] = ''
    result = '\n'.join(lines) + '\n'
    if [token['text'] for token in tokenize(result)] != [token['text'] for token in tokens]:
        raise ValueError('For-header probe changed significant Java lexemes')
    return result
