"""The terminal must never treat an incomplete or contradictory packet as a successful walk."""
from argparse import Namespace
from contextlib import redirect_stderr, redirect_stdout
from copy import deepcopy
from io import StringIO
import json
import unittest
from unittest.mock import Mock
from uuid import uuid4

from recall import unique
from around_command import run


def uid():
    return str(uuid4())


class Around(unittest.TestCase):
    def setUp(self):
        self.args = Namespace(id=uid(),depth=2,direction="both",field=[],text=False)
        root = dict(id=self.args.id,revision=2,version=2,title="Draft",source="Test",type="example",distance=0)
        other = dict(root,id=uid(),title="界"*38+"\x1b[31m",distance=1)
        link = dict(id=uid(),revision=2,version=2,source="Contract",label="requires")
        edge = dict(origin=other["id"], target=root["id"],direction="in",distance=1,field="needs",link=link)
        self.packet = dict(schema=2,project="test",id=root["id"],depth=2,direction="both",fields=[],
                           version=2,items=[root,other],steps=[edge])

    def invoke(self, packet=None, status=200, expected=0):
        conn = Mock()
        res = conn.getresponse.return_value
        res.status, res.read.return_value = status, json.dumps(packet or self.packet).encode()
        with redirect_stdout(StringIO()) as out, redirect_stderr(StringIO()) as err:
            self.assertEqual(run(self.args,conn,{},"test",unique),expected)
        if expected:
            self.assertFalse(out.getvalue())
            self.assertTrue(err.getvalue())
            self.assertNotIn("Contract",err.getvalue())
            return err.getvalue()
        self.assertFalse(err.getvalue())
        return out.getvalue()

    def test_incoming_direction_and_narrow_display(self):
        self.assertEqual(json.loads(self.invoke()),self.packet)
        self.args.text = True
        display = self.invoke()
        self.assertNotIn("\x1b",display)
        self.assertIn("Entrante",display)
        self.assertIn("requires Draft",display)
        self.assertNotIn("Draft requires",display)
        for line in display.splitlines():
            self.assertLessEqual(len(line)+line.count("界"),40)

    def test_empty_is_not_no_impact_and_errors_are_distinct(self):
        self.packet["items"].pop()
        self.packet["steps"] = []
        self.args.text = True
        self.assertIn("Sin conexiones visibles",self.invoke())
        for status in (400,401,403,404):
            self.invoke(status=status,expected=2)
        self.invoke(status=503,expected=1)
        self.assertIn("--direction out",self.invoke(status=422,expected=1))
        self.args.field=["a,b"]
        self.invoke(expected=2)

    def test_unreliable_packet_suppresses_every_result(self):
        for change in (dict(id=uid()),dict(depth=1),dict(direction="out"),dict(fields=["x"]),
                       dict(version=True),dict(project="other"),dict(items=[]),dict(steps=[])):
            self.invoke(dict(self.packet,**change),expected=1)
        for change in (dict(distance=2),dict(distance=3),dict(direction="out"),dict(target=uid()),dict(origin=uid())):
            data = deepcopy(self.packet)
            data["steps"][0].update(change)
            self.invoke(data,expected=1)
        extra = deepcopy(self.packet)
        extra["steps"].append(extra["steps"][0])
        self.invoke(extra,expected=1)

    def test_context_must_agree_with_visible_identity_fields(self):
        src, dst = self.packet["items"]
        for row in (src, dst):
            row.update(reading=uid(),source_revision="rev",producer="Reader",repository="web",
                       key=dict(area="Editor"),received_at="2026-03-01T10:00:00Z")
        pointer = dict(status="resolved",field="emits",position=1,by="name",repository="web",
                       context=dict(area="Editor",team="A"),direction="out",
                       literal=dict(type=dst["type"],name="Saved"),
                       target=dict(id=dst["id"],revision=dst["revision"],source=dst["source"],changed=dst["received_at"]))
        step = dict(origin=src["id"],target=dst["id"],field="emits",distance=1,direction="out",reference=pointer)
        self.packet["steps"] = [step]
        self.invoke()
        for row in (src, dst):
            row["key"]["area"] = "Viewer"
            self.invoke(expected=1)
            row["key"]["area"] = "Editor"
        self.packet["items"].pop()
        del step["target"], pointer["target"]
        pointer.update(status="unresolved",by="key",literal=dict(type=dst["type"],key=dict(area="Viewer")))
        self.invoke(expected=1)
        pointer["literal"]["key"]["area"] = "Editor"
        self.invoke()

    def test_external_key_cannot_bridge_two_repositories(self):
        rows = self.packet["items"]
        for row,distance in zip(rows,(0,2)):
            row.update(distance=distance,reading=uid(),source_revision="rev",producer="Reader",repository="web",
                       key=dict(name="A"),received_at="2026-03-01T10:00:00Z")
        pointer = dict(status="external",field="work",position=1,by="work",repository="web",context={},
                       direction="out",literal=dict(system="tracker",id="B"))
        self.packet["steps"]=[dict(origin=row["id"],field="work",distance=i+1,direction=("out","in")[i],
                                   reference=deepcopy(pointer)) for i,row in enumerate(rows)]
        self.args.text=True
        self.assertIn("Trabajo externo",self.invoke())
        rows[1]["repository"]=self.packet["steps"][1]["reference"]["repository"]="elsewhere"
        self.invoke(expected=1)
