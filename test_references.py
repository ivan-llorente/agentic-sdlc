"""Contract checks for the terminal. The service owns resolution."""
from argparse import Namespace
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
import unittest
from unittest.mock import Mock
from uuid import uuid4

from recall import unique
from references_command import run


class ReferenceReads(unittest.TestCase):
    def setUp(self):
        self.subject = str(uuid4())
        self.origin = dict(id=self.subject, revision=2, version=2, reading=str(uuid4()), title="Line\n\x1b[31m",
                           repository="acme/web", source="editor", producer="index", source_revision="c2",
                           received_at="2026-03-20T15:40:00Z", type="case")
        self.pointer = dict(field="emits", position=1, by="name", literal=dict(type="event", name="A"),
                            repository="acme/web", direction="out", context=dict(area="editor"), status="unresolved")
        self.result = dict(project="test", schema=2, origin=self.origin, references=[self.pointer])

    def invoke(self, status=200, expected=0, human=False):
        conn = Mock()
        response = conn.getresponse.return_value
        response.status = status
        response.read.return_value = json.dumps(self.result).encode()
        with redirect_stdout(StringIO()) as out, redirect_stderr(StringIO()) as err:
            self.assertEqual(run(Namespace(id=self.subject, text=human), conn, {}, "test", unique), expected)
        if expected:
            self.assertFalse(out.getvalue())
            self.assertTrue(err.getvalue())
            self.assertNotIn("editor", err.getvalue())
        return out.getvalue()

    def test_json_and_accessible_output(self):
        self.assertEqual(json.loads(self.invoke()), self.result)
        display = self.invoke(human=True)
        self.assertNotIn("\x1b", display)
        self.assertIn("Sin destino visible", display)
        self.assertIn("emits[1]", display)
        self.assertLessEqual(max(map(len, display.splitlines())), 40)

    def test_missing_and_no_permission(self):
        for status in (400, 401, 403, 404):
            self.invoke(status, 2)
        self.invoke(503, 1)
        self.subject = "invalid"
        self.invoke(expected=2)

    def test_bad_evidence_never_printed_as_no_results(self):
        for patch in (dict(project="other"), dict(schema=True), dict(origin=dict(self.origin, id=str(uuid4()))),
                      dict(references=[dict(self.pointer, status="resolved")]),
                      dict(references=[dict(self.pointer, position=2)]),
                      dict(references=[dict(self.pointer, target=dict(id="secret"))])):
            with self.subTest(patch=patch):
                original = self.result
                self.result = dict(self.result, **patch)
                self.invoke(expected=1)
                self.result = original

    def test_inconsistent_target_modes_and_scalars(self):
        for value in ([], {}, 2**53, -(2**53), None, 1.5, "", "  ", "\0", "x" * 501, False, 0, "0"):
            literal = dict(type="event", key=dict(code=value))
            self.result["references"] = [dict(self.pointer, by="key", literal=literal)]
            self.invoke(expected=0 if value in (False, 0, "0") else 1)
        pin = dict(type="event", id=self.subject, revision=2)
        self.result["references"] = [dict(self.pointer, by="revision", literal=pin, status="ambiguous")]
        self.invoke(expected=1)
        self.result["references"] = [dict(self.pointer, by="work", literal=dict(system="tracker", id="T"),
                                          status="external", context={}, repository=None)]
        self.invoke(expected=1)
