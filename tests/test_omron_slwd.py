"""Check that malformed SLWD does not silently turn into an empty table."""

from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills/plc-omron-code-locator/scripts"))
from smc2_payload import parse_payload


def parse(*lines, header="[SLWD version=1.0]"):
    source = "\r\n".join((header, "_EN=Variables", "+GN=VAR\tGVT=Group", *lines))
    return parse_payload(source.encode("utf-8-sig"), "Variables/")


class SlwdIntegrity(unittest.TestCase):
    def test_single_plus_is_not_an_empty_table(self):
        fmt, rows, issues = parse("+D=BOOL\tN=Faint")
        self.assertEqual((fmt, rows), ("slwd", []))
        self.assertEqual(len(issues), 1)
        self.assertTrue(issues[0].startswith("L4 疑似损坏的 SLWD 声明"))
        self.assertNotIn("Faint", issues[0])

    def test_malformed_prefixes_keep_both_valid_neighbors_and_groups(self):
        for malformed in ("+D=BOOL", "  + D=BOOL", "+d=BOOL", "++D:BOOL", "+++D=BOOL", "D=BOOL"):
            with self.subTest(prefix=malformed):
                first, last = "++D=INT\tN=Start", "++D=INT\tN=End"
                _, rows, issues = parse(first, malformed + "\tN=Faint\tAT=%I0.00", "+GN=Output", last)
                self.assertEqual([(r["raw"], r["location"], r["group"]) for r in rows],
                                 [(first, "L4", "VAR"), (last, "L7", "Output")])
                self.assertNotIn("AT", rows[0])
                self.assertTrue(issues and issues[0].startswith("L5 疑似损坏的 SLWD 声明"))

    def test_all_suspect_lines_report_their_own_location(self):
        _, rows, issues = parse("+D=INT\tN=One", "+D", "+N=Two", "++D=INT\tN=Three")
        self.assertEqual([i.split()[0] for i in issues], ["L4", "L5", "L6"])
        self.assertEqual([r["N"] for r in rows], ["Three"])

    def test_valid_metadata_and_empty_groups_are_not_failed_declarations(self):
        for header in ("[SLWD]", "[SLWD version=1.0]", "/SLWD version=1.0"):
            with self.subTest(header=header):
                self.assertEqual(parse("+Description=visible", "+GN=Next", header=header),
                                 ("empty", [], []))

    def test_ambiguous_plus_continuation_is_not_silently_lost(self):
        for tail in ("+", "+ 2", "  + second", "+IV=2"):
            with self.subTest(tail=tail):
                _, rows, issues = parse("+", "++D=INT\tN=Idx\tIV=1", tail,
                                        "+GN=VAR_OUTPUT", "++D=BOOL\tN=Done")
                self.assertEqual([(i.location, i.code) for i in issues], [("L6", "malformed_declaration")])
                self.assertEqual(rows[-1]["group"], "VAR_OUTPUT")
        self.assertFalse(parse("++D=INT\tN=Idx", "+Description=visible")[2])

    def test_missing_type_or_name_is_not_reconstructed(self):
        for raw in ("++D=\tN=Name", "++D=INT", "++D=BOOL\tN=", "++D=BOOL N=Name"):
            with self.subTest(raw=raw):
                fmt, rows, issues = parse(raw)
                self.assertEqual((fmt, rows[0]["raw"]), ("slwd", raw))
                self.assertTrue(issues and issues[0].startswith("L4 "))

    def test_missing_delimiter_never_establishes_an_address(self):
        for separator in (" ", "$t"):
            with self.subTest(separator=separator):
                raw = "++D=BOOL\tN=Start" + separator + "AT=%I0.00"
                _, rows, issues = parse(raw)
                self.assertTrue(issues and issues[0].startswith("L4 疑似损坏的 SLWD 声明"))
                self.assertEqual(rows[0]["raw"], raw)
                self.assertNotIn("AT", rows[0])

    def test_duplicate_field_keeps_first_value_and_source(self):
        raw = "++D=BOOL\tN=First\tN=Second"
        _, rows, issues = parse(raw)
        self.assertEqual((rows[0]["N"], rows[0]["raw"]), ("First", raw))
        self.assertTrue(any(i.startswith("L4 ") and "重复" in i for i in issues))

    def test_comment_and_real_continuation_remain_distinct(self):
        first = "++D=BOOL\tN=Ready\tCom=example +D=BOOL$tAT=not_an_address"
        _, rows, issues = parse(first, "next line\tIV=TRUE", "+D=BOOL\tN=Faint")
        self.assertEqual([i.split()[0] for i in issues], ["L6"])
        self.assertEqual(rows[0]["location"], "L4-5")
        self.assertEqual(rows[0]["IV"], "TRUE")
        self.assertNotIn("AT", rows[0])
