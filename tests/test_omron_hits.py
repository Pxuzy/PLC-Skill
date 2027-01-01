"""Synthetic ST and ladder fields for location-aware text searches."""

import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "plc-omron-code-locator" / "scripts"))

from smc2_hits import MAX_OCCURRENCES, search_text


def hits(source, *terms, whole=False, st=True):
    terms = [term.casefold() for term in terms]
    patterns = {t: re.compile(rf"(?<!\w){re.escape(t)}(?!\w)", re.ASCII) for t in terms} if whole else {}
    return list(search_text(source, terms, patterns, st=st))


class TextHits(unittest.TestCase):
    def test_casefold_expansion_counts_each_term_once_per_source_column(self):
        locations = hits("ßS", "s", "ss")[0][3]
        self.assertEqual([(p["column"], p["term"]) for p in locations],
                         [(1, "s"), (1, "ss"), (2, "s")])
        many = hits("ß" * MAX_OCCURRENCES, "s")[0][3]
        self.assertEqual(len(many), MAX_OCCURRENCES)
        self.assertEqual(many[-1]["column"], MAX_OCCURRENCES)

    def test_mixed_line_preserves_case_order_and_source_columns(self):
        line = "ß: 变量 := '变量'; a:= X; // 变量"
        [(number, original, terms, locations)] = hits(line, "x", "变量")
        self.assertEqual((number, original, terms), (1, line, ["x", "变量"]))
        self.assertEqual(locations, [
            {"term": "变量", "column": 4, "kind": "code"},
            {"term": "变量", "column": 11, "kind": "string"},
            {"term": "x", "column": 20, "kind": "code"},
            {"term": "变量", "column": 26, "kind": "comment"},
        ])

    def test_block_state_across_nonmatching_lines_and_nested_comments(self):
        source = "(* outer\r\n (* nested ' // *)\nxHit\r*) xHit; // (*\u2028xHit"
        found = hits(source, "xhit")
        self.assertEqual([(n, pos[0]["kind"]) for n, _, _, pos in found],
                         [(3, "comment"), (4, "code"), (5, "code")])

    def test_iec_escaped_quotes_and_delimiters(self):
        source = """s:='a$' // x'; t:="b$" (* x"; u:='$$'; x; // x"""
        locations = hits(source, "x")[0][3]
        self.assertEqual([a["kind"] for a in locations], ["string", "string", "code", "comment"])

    def test_cross_region_and_ordinary_field(self):
        mixed = hits("a//note", "a//note")[0][3]
        self.assertEqual(mixed[0]["kind"], "unknown")
        self.assertEqual(hits("'unterminated", "term")[0][3][0]["kind"], "unknown")
        field = hits("// x", "x", st=False)[0][3]
        self.assertEqual(field, [{"term": "x", "column": 4, "kind": "field"}])

    def test_overflow_keeps_line_and_scans_block_opener_after_last_hit(self):
        first, second = hits("x" * 50_000 + " (*\nx *) x", "x")
        self.assertEqual(len(first[3]), MAX_OCCURRENCES + 1)
        self.assertEqual(second[3], [{"term": "x", "column": 1, "kind": "comment"},
                                     {"term": "x", "column": 6, "kind": "code"}])

    def test_overlapping_whole_word_literal_matches(self):
        positions = hits("x.x.x", "x.x", whole=True)[0][3]
        self.assertEqual([p["column"] for p in positions], [1, 3])

    def test_whole_word_and_literal_term_keep_original_line_filter(self):
        source = "x12 := x1_2;\rY := Rack.X1[0]; // x1"
        [(n, line, terms, locations)] = hits(source, "rack.x1[0]", "x1", whole=True)
        self.assertEqual((n, line, terms), (2, source.splitlines()[1], ["rack.x1[0]", "x1"]))
        self.assertEqual([x["kind"] for x in locations], ["code", "code", "comment"])
        self.assertEqual([x["column"] for x in locations], [6, 11, 21])
