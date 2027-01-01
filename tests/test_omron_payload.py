"""Synthetic, in-memory payloads. No PLC files or vendor tools required."""

import codecs
import json
import sys
import unittest
from pathlib import Path
from xml.sax.saxutils import escape

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "skills" / "plc-omron-code-locator" / "scripts"))

from smc2_payload import draw_segment, parse_payload, safe_xml


class XML(unittest.TestCase):
    def test_encoding_and_declarations(self):
        for enc in ("utf-8", "utf-8-sig", "utf-16", "utf-32"):
            with self.subTest(enc=enc):
                header = enc.replace("-sig", "")
                xml = f'<?xml version="1.0" encoding="{header}"?><r a="轴"/>'
                self.assertEqual(safe_xml(xml.encode(enc)).get("a"), "轴")
                with self.assertRaisesRegex(ValueError, "DTD"):
                    safe_xml('<!DOCTYPE r [<!ENTITY a "x">]><r>&a;</r>'.encode(enc))
        for bad in (b"<r>\xff</r>", "<r/>".encode("utf-16le"), b"<r>", b"<r>" * 129 + b"</r>" * 129,
                    b'<?xml version="1.0" encoding="iso-8859-1"?><r/>'):
            with self.assertRaises(ValueError):
                safe_xml(bad)
            self.assertEqual(parse_payload(bad, "")[0], "unknown")

    def test_st_multiple_texts_and_entities(self):
        xml = ('<StructuredTextModel xmlns="urn:model">'
               '<Text>A := &amp;lt;&#xD;IF A &lt; 2</Text><Text/>'
               '<Text><![CDATA[(* &lt; *)]]>&#13;&#10;结束</Text></StructuredTextModel>')
        fmt, rows, issues = parse_payload(xml.encode(), "PouBody/Ladder")
        self.assertEqual((fmt, issues), ("st", []))
        self.assertEqual([r["text"] for r in rows], ["A := &lt;\rIF A < 2", "", "(* &lt; *)\r\n结束"])
        self.assertEqual(rows[-1]["location"], "/StructuredTextModel[1]/Text[3]")
        self.assertEqual(parse_payload(b"<data><Text>Other</Text></data>", "PouBody/StructuredText")[0], "xml")

    def test_st_string_and_encryption(self):
        def read(value):
            model = ('<StructuredTextModel xmlns:i="urn:type" i:type="a:string">'
                     f'{escape(value)}</StructuredTextModel>')
            return parse_payload(model.encode(), "PouBody/StructuredText")

        self.assertEqual(read("A := B;")[1][0]["text"], "A := B;")
        self.assertEqual(read("opaque")[0], "unknown")
        self.assertEqual(read(" ")[0], "empty")
        unsupported = b"<StructuredTextModel><Other>content</Other></StructuredTextModel>"
        self.assertEqual(parse_payload(unsupported, "")[0], "unknown")
        encrypted = ('<?xml version="1.0"?><e:EncryptedFile xmlns:e="urn:e" Checksum="abc">'
                     '<EncryptionLock>locked</EncryptionLock><Data>private-data</Data></e:EncryptedFile>')
        for fmt, rows, issues in (read(encrypted), parse_payload(encrypted.encode(), "")):
            self.assertEqual((fmt, issues), ("encrypted", []))
            self.assertEqual((rows[0]["Checksum"], rows[0]["EncryptionLock"]), ("abc", "locked"))
            self.assertNotIn("private-data", str(rows))
        self.assertEqual(read("<!DOCTYPE r><EncryptedFile/>")[0], "unknown")

    def test_st_mixed_models_keep_source_order_and_locations(self):
        xml = ('<data xmlns:i="urn:type"><Text>outside</Text>'
               '<StructuredTextModel i:type="a:string">A := B;</StructuredTextModel>'
               '<StructuredTextModel><Text>C := D;</Text></StructuredTextModel>'
               '<StructuredTextModel i:type="a:string">E := F;</StructuredTextModel></data>')
        fmt, rows, issues = parse_payload(xml.encode(), "PouBody/StructuredText")
        self.assertEqual((fmt, issues), ("st", []))
        self.assertEqual(rows, [
            {"location": "/data[1]/StructuredTextModel[1]/string", "text": "A := B;"},
            {"location": "/data[1]/StructuredTextModel[2]/Text[1]", "text": "C := D;"},
            {"location": "/data[1]/StructuredTextModel[3]/string", "text": "E := F;"},
        ])

    def test_st_unread_model_does_not_hide_siblings_or_prove_completeness(self):
        protected = "<EncryptedFile><StructuredTextModel><Text>HIDDEN</Text></StructuredTextModel></EncryptedFile>"
        readable = "<StructuredTextModel><Text>readable</Text></StructuredTextModel>"
        for body in (protected, escape(protected), escape("<!DOCTYPE r><r/>"), "opaque", "<Other/>"):
            with self.subTest(body=body):
                xml = (f'<data>{readable}<StructuredTextModel type="string">{body}</StructuredTextModel>'
                       f'{readable}</data>')
                fmt, rows, issues = parse_payload(xml.encode(), "PouBody")
                self.assertEqual(fmt, "st")
                self.assertEqual([r["text"] for r in rows], ["readable", "readable"])
                self.assertTrue(any("StructuredTextModel[2]" in i for i in issues))
                self.assertNotIn("HIDDEN", repr((rows, issues)))

    def test_xml_coordinates_preserve_same_name_siblings(self):
        xml = (' <data xmlns:t="urn:task"><t:AssociatedProgramData ProgramName="P" SequenceNumber="3"/>'
               '<DataType Name="A"><DataType Name="B"/></DataType>'
               '<Axis><CurrentValue>0</CurrentValue></Axis>'
               '<PdoMapping><PdoEntry Index="1"/><PdoEntry Index="2"/></PdoMapping></data>')
        fmt, rows, issues = parse_payload(xml.encode("utf-8-sig"), "")
        self.assertEqual((fmt, issues), ("xml", []))
        self.assertEqual(rows[1]["attributes"]["SequenceNumber"], "3")
        self.assertEqual(rows[1]["qname"], "{urn:task}AssociatedProgramData")
        self.assertEqual(rows[3]["location"], "/data[1]/DataType[1]/DataType[1]")
        self.assertEqual(rows[5]["text"], "0")
        self.assertEqual(rows[-1]["location"], "/data[1]/PdoMapping[1]/PdoEntry[2]")

    def test_sensitive_xml_values_omitted(self):
        xml = ('<data token="HIDDEN" id="1"><AccountPassword><CurrentValue>HIDDEN</CurrentValue>'
               '<Option Value="HIDDEN"/></AccountPassword><私钥>HIDDEN</私钥>'
               '<Setting Name="AccessKey" Value="HIDDEN"/><Axis>2</Axis></data>')
        fmt, rows, issues = parse_payload(xml.encode(), "")
        self.assertEqual(fmt, "xml")
        self.assertTrue(issues)
        self.assertNotIn("HIDDEN", repr((rows, issues)))
        self.assertEqual(rows[0]["attributes"]["id"], "1")
        self.assertEqual(rows[-1]["text"], "2")


class Declarations(unittest.TestCase):
    def test_headers_multiline_and_groups(self):
        declaration = ("++D=ARRAY[0..2] OF REAL\tN=pos\tCom=位置$t轴\tAT=MC://_MC_AX[0]\tOther=x=y"
                       "\r\n  more=value")
        for header in ("[SLWD]", "[SLWD version=1.0]", "/SLWD version=1.0"):
            text = (f"{header}\r\n+GN=VAR\tGVT=default\r\n{declaration}\r\n"
                    "++D=BOOL\tN=x\tAT=%I0.00\r\n+GN=IO\r\n++D=TON\tN=t\tG=Input")
            fmt, rows, issues = parse_payload(text.encode("utf-8-sig"), "Variables/")
            self.assertEqual(fmt, "slwd")
            self.assertEqual(rows[0]["D"], "ARRAY[0..2] OF REAL")
            self.assertEqual(rows[0]["location"], "L3-4")
            self.assertEqual(rows[0]["raw"], declaration)
            self.assertEqual(rows[0]["Other"], "x=y")
            self.assertEqual(rows[0]["AT"], "MC://_MC_AX[0]")
            self.assertEqual((rows[0]["Com"], rows[0]["comment"]), ("位置$t轴", "位置 轴"))
            self.assertEqual([r["group"] for r in rows], ["VAR", "VAR", "Input"])
            self.assertEqual((rows[2]["GN"], rows[2]["G"]), ("IO", "Input"))
            self.assertEqual(issues, [])

    def test_continuation_columns_require_real_tabs(self):
        for nl in ("\n", "\r\n"):
            with self.subTest(nl=nl):
                declaration = ("++D=BOOL\tN=xStart\tCom=first line" + nl +
                               "second line\tAT=%I0.01\tIV=TRUE" + nl + "\tG=Input")
                text = nl.join(("[SLWD]", "+GN=VAR", declaration, "++D=BOOL\tN=xOther"))
                fmt, rows, issues = parse_payload(text.encode(), "Variables/")
                self.assertEqual((fmt, issues), ("slwd", []))
                row = rows[0]
                self.assertEqual((row["raw"], row["location"]), (declaration, "L3-5"))
                self.assertEqual((row["AT"], row["IV"], row["group"]), ("%I0.01", "TRUE", "Input"))
                self.assertTrue(all(isinstance(value, str) for value in row.values()))
                self.assertEqual(rows[1]["group"], "VAR")
                self.assertNotIn("AT", rows[1])

    def test_unconfirmed_continuation_fields_stay_in_raw(self):
        for tail in ("AT=%I0.01", "comment AT=%I0.01", "comment$tAT=%I0.01",
                     "\tUnknown=AT=%I0.01"):
            with self.subTest(tail=tail):
                declaration = f"++D=BOOL\tN=xStart\tCom=first line\n{tail}"
                _, rows, issues = parse_payload(("[SLWD]\n" + declaration).encode(), "Variables/")
                self.assertEqual(rows[0]["raw"], declaration)
                self.assertNotIn("AT", rows[0])
                self.assertNotIn("Unknown", rows[0])
                self.assertTrue(issues)

    def test_continuation_never_overwrites_existing_fields(self):
        declaration = ("++D=BOOL\tN=xStart\tAT=%I0.00\tCom=original\n"
                       "\tAT=%I0.01\tN=xOther\tCom=changed\tIV=TRUE\tIV=FALSE")
        _, rows, issues = parse_payload(("[SLWD]\n" + declaration).encode(), "Variables/")
        row = rows[0]
        self.assertEqual((row["AT"], row["N"], row["Com"], row["IV"]),
                         ("%I0.00", "xStart", "original", "TRUE"))
        self.assertEqual(row["raw"], declaration)
        self.assertTrue(any("重复" in issue for issue in issues))

    def test_empty_and_broken_are_distinct(self):
        for raw in (b"", b"<Variables/>", b"[SLWD]\n+GN=VAR"):
            self.assertEqual(parse_payload(raw, "Variables/"), ("empty", [], []))
        self.assertEqual(parse_payload(b"++D=BOOL\tN=x", "Variables/")[0], "unknown")
        self.assertTrue(parse_payload(b"[SLWD]\nunsupported content", "")[2])
        self.assertTrue(parse_payload(b"[SLWD]\n++D=BOOL\tN=x\tN=y\n++D=", "Variables/")[2])


class Ladder(unittest.TestCase):
    def test_concatenated_json_and_recovery(self):
        code = 'X := "a\\"b";\r\n{(* } *)}\n'
        first = json.dumps({"CLs": [{"__type": "IST", "TXT": code}], "CMT": "段注释"})
        broken = '{"CLs": [{"TXT": "}{}", bad}]}'
        last = '{"CLs":[{"__type":"FB","In":[{"Arg":"PT"}]}],"LRI":1,"RRI":9}'
        for payload in (first, first.replace(r"\r\n", "\r\n")):
            raw = f"{payload}\ufeff {broken}{last}".encode("utf-8-sig")
            fmt, rows, issues = parse_payload(raw, "")
            self.assertEqual(fmt, "ladder")
            self.assertEqual([s["segment"] for s in rows], [1, 3])
            self.assertEqual(rows[0]["data"]["CLs"][0]["TXT"], code)
            self.assertEqual(rows[1]["data"]["CLs"][0]["In"][0]["Arg"], "PT")
            self.assertEqual(rows[1]["data"]["RRI"], 9)
            self.assertIn("segment[2]", issues[-1])
            self.assertEqual(len(issues), 1 if payload == first else 2)

    def test_invalid_segment_shape_and_truncated_tail(self):
        text = b'{"CLs":null} {"CLs":[1]} {"CLs":[],"CLs":[]} {"CLs":[]} {"CLs":['
        fmt, rows, issues = parse_payload(text, "PouBody/MultipartLadder")
        self.assertEqual((fmt, [r["segment"] for r in rows]), ("ladder", [4]))
        self.assertEqual(len(issues), 4)
        self.assertIn("segment[5]", issues[-1])

    def test_nonfinite_numbers_and_unpaired_surrogates(self):
        text = br'{"CLs":[],"X":1e999}{"CLs":[],"CMT":"\ud800"}{"CLs":[]}'
        fmt, rows, issues = parse_payload(text, "")
        self.assertEqual((fmt, [r["segment"] for r in rows]), ("ladder", [3]))
        self.assertEqual(len(issues), 2)
        json.dumps(rows, ensure_ascii=False, allow_nan=False).encode()

    def test_bounded_coordinate_drawing(self):
        row = {"CLs": [{"__type": "LD", "Var": "x", "Not": True, "X": 0, "Y": 0},
                       {"__type": "HL", "X": 1, "Y": 0},
                       {"__type": "ST", "Var": "z", "X": 2, "Y": 0},
                       {"__type": "IST", "TXT": "x := 1;"},
                       {"__type": "JMP", "X": 10**16, "Y": 88}],
               "VLs": [{"X": 1, "Y": 0}]}
        drawing = draw_segment(row)
        self.assertIn("!LD:x", drawing)
        self.assertIn("|---", drawing)
        self.assertIn("ST:z", drawing)
        self.assertIn("2 items", drawing)
        self.assertLess(len(drawing), 3000)
        self.assertIn("Topology sketch", drawing)
        self.assertIn("IST[1 lines]", drawing)

    def test_draw_topology_sketch_without_coordinates(self):
        row = {"CLs": [{"__type": "LD", "Var": "FaultA"},
                       {"__type": "LD", "Var": "FaultB", "Y": 1},
                       {"__type": "ST", "Var": "AnyFault", "X": 1}],
               "VLs": [{"X": 1}], "CMT": "Fault summary"}
        drawing = draw_segment(row)
        self.assertIn("Topology sketch", drawing)
        self.assertIn("LD:FaultA -- ST:AnyFault", drawing)
        self.assertIn("LD:FaultB", drawing)
        self.assertIn("Vertical joins", drawing)
        self.assertIn("Comment: Fault summary", drawing)


class Binary(unittest.TestCase):
    def test_nrbf_nine_byte_signature_and_bounded_evidence(self):
        signature = bytes.fromhex("00 01 00 00 00 FF FF FF FF")
        self.assertEqual(parse_payload(signature[:8], "")[0], "unknown")
        for prefix in (b"", codecs.BOM_UTF8):
            raw = prefix + signature + b"Omron.Cxap.Example\0" + b"a" * 100_000
            fmt, rows, issues = parse_payload(raw, "")
            self.assertEqual(fmt, "nrbf")
            self.assertIn("未反序列化", issues[0])
            self.assertEqual(rows, [{"location": f"bytes[{len(prefix)}:{len(prefix) + 9}]",
                                     "signature": signature.hex().upper()}])
