"""Diagnostic ranking for tptc probe; these heuristics never establish a byte match."""
from __future__ import annotations
from copy import deepcopy


def exclusive_windows(target: bytes, candidates: dict[str, bytes], size=32):
    """Count disjoint target blocks found in exactly one candidate's code.

    Exact byte windows help with smart-linked units whose routines move. No
    address normalization or instruction-equivalence claim is made. Counts are
    relative only to the supplied candidates, not to every Borland release.
    """
    if size < 1:
        raise ValueError('Fingerprint window size must be positive')
    owners = {}
    for name, code in candidates.items():
        for offset in range(len(code) - size + 1):
            block = code[offset:offset + size]
            owners.setdefault(block, set()).add(name)
    counts = dict.fromkeys(candidates, 0)
    next_offset = dict.fromkeys(candidates, 0)
    for offset in range(len(target) - size + 1):
        found = owners.get(target[offset:offset + size], set())
        if len(found) == 1:
            name = next(iter(found))
            if offset >= next_offset[name]:
                counts[name] += 1
                next_offset[name] = offset + size
    return counts


def rank_candidates(candidates):
    rows = deepcopy(candidates)
    matches = []
    for row in rows:
        units = list(row['units'].values())
        row['matching_units'] = sum(bool(unit.get('matched')) for unit in units)
        row['exclusive_exact_windows'] = sum(unit.get('exclusive_exact_windows', 0) for unit in units)
        row['unexplained'] = sum(unit.get('unexplained', 0) for unit in units)
        if units and not row.get('errors') and all(unit.get('matched') for unit in units):
            matches.append(row['candidate'])
    incomplete = any(row.get('errors') for row in rows)
    rows.sort(key=lambda row: (-row['matching_units'], -row['exclusive_exact_windows'], row['unexplained'], row['candidate']))
    return {
        'status': 'incomplete' if incomplete else 'unique_rtl_match' if len(matches) == 1 else 'ambiguous' if matches else 'inconclusive',
        'selected': matches[0] if len(matches) == 1 and not incomplete else None,
        'candidates': rows,
        'warning': 'Rankings and exact-window counts are diagnostic only. A unique RTL match is not a whole-program proof; confirm with gate.py exact.',
    }
