"""Contract checks for the structured method beside legacy decision search."""
from argparse import Namespace
from contextlib import redirect_stderr, redirect_stdout
from copy import deepcopy
from io import BytesIO, StringIO
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4

import test_flow
from recall import unique
from find_command import run


class Structured(unittest.TestCase):
    def setUp(self):
        literal = dict(type="route", name="/drafts")
        self.query = dict(types=["service"], repositories=["north"], where=[dict(field="routes", holds=literal)])
        row = dict(field="routes", position=1, by="name", literal=literal, repository="north", context=dict(area="Editor"))
        item = dict(id=str(uuid4()), revision=3, version=2, title="界"*38+"\x1b[34m", source="example",
                    type="service", key=dict(name="Draft"), repository="north", producer="index", source_revision="v2",
                    reading=str(uuid4()), received_at="2026-03-01T10:00:00Z",
                    values=dict(name="Draft",area="Editor"), declarations=[row])
        self.packet = dict(project="lab",schema=2,version=2,query=self.query,limit=20,more=False,items=[item])

    def invoke(self, packet=None, status=200, expected=0, text=False, body=None):
        conn = Mock()
        res = conn.getresponse.return_value
        res.status, res.read.return_value = status, json.dumps(packet or self.packet).encode()
        raw = body or json.dumps(self.query).encode()
        with patch("sys.stdin") as stdin, redirect_stdout(StringIO()) as out, redirect_stderr(StringIO()) as err:
            stdin.buffer = BytesIO(raw)
            self.assertEqual(run(Namespace(text=text), conn, {}, "lab", unique), expected)
        if expected:
            self.assertFalse(out.getvalue())
            self.assertTrue(err.getvalue())
            self.assertNotIn("example",err.getvalue())
            return err.getvalue()
        conn.request.assert_called_once_with("POST", "/v2/find", raw, {})
        self.assertFalse(err.getvalue())
        return out.getvalue()

    def test_limit_and_sanitized_output(self):
        self.assertEqual(json.loads(self.invoke()), self.packet)
        self.query["limit"] = self.packet["limit"] = 1
        self.packet["more"] = True
        output = self.invoke(text=True)
        self.assertTrue(output.startswith("Hay más"))
        self.assertIn("Verificar destino con around", output)
        self.assertIn("routes[1]", output)
        self.assertNotIn("\x1b", output)
        self.assertTrue(all(len(line)+line.count("界") <= 40 for line in output.splitlines()))

    def test_empty_is_not_failure(self):
        self.packet["items"] = []
        self.assertIn("0 coincidencias visibles", self.invoke(text=True))
        for status in (401,403):
            self.assertIn("Acceso denegado",self.invoke(status=status,expected=2))
        self.invoke(status=400,expected=2)
        self.invoke(status=503,expected=1)
        for body in (b"[]", b'{"types":[]}', b'{"types":["service"],"types":["x"]}', b"x"*65537):
            self.invoke(body=body,expected=2)

    def test_scope_and_integrity_checked_before_printing(self):
        for change in (dict(project="other"),dict(version=True),dict(more=1),dict(more=True),
                       dict(query=dict(self.query, types=["other"])),dict(limit=1),dict(items=self.packet["items"]*2)):
            self.invoke(dict(self.packet,**change),expected=1)
        for change in (dict(type="route"),dict(source=""),dict(revision=1),dict(repository="elsewhere"),
                       dict(key=dict(name="B")),dict(declarations=[]),dict(values=dict(name="Draft",area="Viewer"))):
            packet = deepcopy(self.packet)
            packet["items"][0].update(change)
            self.invoke(packet,expected=1)
        for change in (dict(repository="elsewhere"),dict(literal=dict(type="route",name="/other")),
                       dict(status="resolved"),dict(context=dict(area="Other")),dict(position=True)):
            packet = deepcopy(self.packet)
            packet["items"][0]["declarations"][0].update(change)
            self.invoke(packet,expected=1)

    def test_boolean_filter_must_not_accept_zero(self):
        self.query["where"] = [{"field":"flag","is":False}]
        item = self.packet["items"][0]
        item["declarations"] = []
        item["values"]["flag"] = False
        self.invoke()
        item["values"]["flag"] = 0
        self.invoke(expected=1)

    def test_negative_filter_requires_known_value_of_the_requested_type(self):
        item = self.packet["items"][0]
        item["declarations"] = []
        for requested, valid, invalid in ((True, False, 1), (0, 1, False), (False, True, 0), (1, 0, True)):
            self.query["where"] = [dict(field="flag", is_not=requested)]
            item["values"]["flag"] = valid
            self.invoke()
            for value in (requested, invalid, "0"):
                item["values"]["flag"] = value
                self.invoke(expected=1)
            del item["values"]["flag"]
            self.invoke(expected=1)

    def test_legacy_and_structured_modes(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        session = test_flow.RoundTrip()
        session.data = Path(tmp.name)
        self.addCleanup(session.doCleanups)
        session.start()
        self.assertEqual(session.cli("find", "Draft")["schema"], 1)
        command = [sys.executable, "-B", str(test_flow.HERE / "recall.py"), "--data", tmp.name, "find"]
        for args, status in [([],2), (["--stdin","x"],2), (["x","--text"],2), (["--stdin"],0)]:
            proc = subprocess.run(command+args,input=b'{"types":["decision"]}', capture_output=True, timeout=10)
            self.assertEqual(proc.returncode,status,proc.stderr)
            if status:
                self.assertFalse(proc.stdout)
            else:
                self.assertEqual(json.loads(proc.stdout)["schema"], 2)
