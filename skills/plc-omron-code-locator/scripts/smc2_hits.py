"""Case-folded text matches with original columns and ST lexical context."""

from heapq import merge
import re


MAX_OCCURRENCES = 1024
MAX_EXCERPT = 160
_BREAK = re.compile(r"\r\n|[\n\r\v\f\x1c-\x1e\x85\u2028\u2029]")
_OPEN = re.compile(r"""//|\(\*|['"]""")
_BLOCK = re.compile(r"\(\*|\*\)")


def _lines(value):
    # Match splitlines() without creating a list for the entire payload.
    start = 0
    for br in _BREAK.finditer(value):
        yield value[start:br.start()]
        start = br.end()
    if start < len(value):
        yield value[start:]


def _regions(line, depth):
    """Yield each region's exclusive end, kind and next block depth."""
    pos = 0
    while pos < len(line):
        if depth:
            token = _BLOCK.search(line, pos)
            if not token:
                yield len(line), "comment", depth
                break
            depth += 1 if token[0] == "(*" else -1
            pos = token.end()
            if not depth or pos == len(line):
                yield pos, "comment", depth
            continue
        token = _OPEN.search(line, pos)
        if not token:
            yield len(line), "code", 0
            break
        if token.start() > pos:
            yield token.start(), "code", 0
        pos = token.end()
        if token[0] == "//":
            yield len(line), "comment", 0
            break
        if token[0] == "(*":
            depth = 1
            if pos == len(line):
                yield pos, "comment", depth
            continue
        # IEC strings use $ to escape the following character.
        while pos < len(line):
            if line[pos] == token[0]:
                pos += 1
                yield pos, "string", 0
                break
            pos += 2 if line[pos] == "$" else 1
        else:
            yield len(line), "unknown", 0


def _positions(text, term, pattern, pos=0):
    while pos < len(text):
        if pattern:
            found = pattern.search(text, pos)
            if not found:
                return
            pos = found.start()
        else:
            pos = text.find(term, pos)
            if pos < 0:
                return
        yield pos, term
        pos += 1


def hidden_excerpt(line, limit, terms, word_patterns):
    """Find the first hit not fully visible in the prefix, even past the position cap."""
    folded = line.casefold()
    expanded = len(line) != len(folded)
    boundary = len(line[:limit].casefold()) if expanded else limit
    first = None
    for term in terms:
        pos = max(0, boundary - len(term) + 1)
        hit = next(_positions(folded, term, word_patterns.get(term), pos), None)
        if hit and (first is None or hit < first):
            first = hit
    if first is None:
        return None
    start, term = first
    end = start + len(term)
    if expanded:
        offset = 0
        for i, char in enumerate(line):
            after = offset + len(char.casefold())
            if offset <= start < after:
                start = i
            if end <= after:
                end = i + 1
                break
            offset = after
    before = max(0, (MAX_EXCERPT - (end - start)) // 2)
    left = max(0, min(start - before, len(line) - MAX_EXCERPT))
    return {"text": line[left:left + MAX_EXCERPT], "start_column": left + 1,
            "hit_column": start + 1, "term_truncated": end - left > MAX_EXCERPT}


def search_text(value, terms, word_patterns, *, st):
    """Yield original lines and at most MAX_OCCURRENCES + one overflow hit."""
    patterns = word_patterns or {}
    depth = 0
    for number, line in enumerate(_lines(value), 1):
        folded = line.casefold()
        if patterns:
            hits = [t for t in terms if patterns[t].search(folded)]
        else:
            hits = [t for t in terms if t in folded]
        if not hits and (not st or (not depth and "(*" not in line)):
            continue
        positions = merge(*(_positions(folded, t, patterns.get(t)) for t in dict.fromkeys(hits)))
        current = next(positions, None)
        occurrences = []
        regions = _regions(folded, depth) if st else [(len(folded), "field", 0)]
        column = offset = 0
        last_column = {}
        for end, kind, depth in regions:
            while current and current[0] < end:
                start, term = current
                if len(line) == len(folded):
                    column = start
                else:
                    # One source character can expand to multiple folded characters.
                    while offset + len(line[column].casefold()) <= start:
                        offset += len(line[column].casefold())
                        column += 1
                    if last_column.get(term) == column:
                        current = next(positions, None)
                        continue
                    last_column[term] = column
                occurrences.append({"term": term, "column": column + 1,
                                    "kind": kind if start + len(term) <= end else "unknown"})
                current = next(positions, None) if len(occurrences) <= MAX_OCCURRENCES else None
        if hits:
            yield number, line, hits, occurrences
