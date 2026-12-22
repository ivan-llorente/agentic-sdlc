"""Contract tests with a real service and a working directory without a checkout."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from urllib.request import Request, urlopen
from uuid import uuid4

from get_command import summary
from lookup import lookup
from test_capture import HERE, SERVER


def concept(name, keys, extra=(), repo=False):
    props = [dict(id=k, label=k, primitive=p, required=True) for k, p in keys + extra]
    spec = dict(owner="Product", practice="writing", scope="organization", fields=[k for k, _ in keys])
    if repo:
        props.append(dict(id="repo", label="Repository", primitive="string", required=True))
        spec.update(owner="Platform", practice="api", scope="repository", repository_field="repo")
    return dict(id=name, label=name, description="Example", properties=props, identity=spec)


def singleton(name, repo, origin):
    entry = concept(name, (), repo=repo)
    entry["identity"]["cardinality"] = "one"
    return dict(entry, origin=origin)


class LookupTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.data = Path(folder.name)
        self.service = subprocess.Popen([sys.executable, "-B", SERVER, "--data", self.data,
                                         "--project", "lab", "--port", "0"],
                                        text=True, stdout=subprocess.PIPE)
        self.addCleanup(self.service.stdout.close)
        self.addCleanup(self.service.wait, 6)
        self.addCleanup(self.service.terminate)
        self.url, self.token = self.service.stdout.readline().strip().split("#")
        self.review("catalog", version=1, source="setup", relations=[], concepts=[
            concept("term", (("code", "string"),), (("meaning", "string"),)),
            concept("route", (("method", "string"), ("pattern", "string")), repo=True),
            singleton("inventory", True, "derived"), singleton("overview", False, "reported"),
            concept("sample", (("number", "integer"), ("flag", "boolean")))])

    def review(self, route, **data):
        request = Request(self.url + "v2/" + route, json.dumps(dict(data, request_id=uuid4().hex)).encode(),
                          {"Authorization": "Bearer " + self.token, "Content-Type": "application/json"})
        with urlopen(request, timeout=5) as response:
            return json.load(response)

    def cli(self, *args, data="", code=0):
        result = subprocess.run([sys.executable, "-B", HERE / "recall.py", "--data", self.data, *args],
                                capture_output=True, input=data, text=True, timeout=8, cwd=self.data)
        self.assertEqual(result.returncode, code, result.stderr)
        if code:
            self.assertFalse(result.stdout)
            self.assertNotIn(self.token, result.stderr)
            return result.stderr
        return result.stdout.strip()

    def add(self, kind, title, source, **values):
        payload = dict(version=2, request_id=uuid4().hex, type=kind, title=title, source=source, values=values)
        return json.loads(self.cli("item", data=json.dumps(payload)))

    def verify(self, row, state="confirmed"):
        return self.review("review", version=2, id=row["id"], revision=row["revision"], state=state)

    def examples(self):
        self.verify(self.add("term", "Borrador", "Glosario v1",
                             code="borrador", meaning="Presupuesto pendiente de envío"))
        self.verify(self.add("route", "Listar borradores", "API v3", method="GET", pattern="/drafts", repo="acme/web"))

    def test_from_catalog_to_one_record(self):
        keys = {k["type"]: k for k in json.loads(self.cli("catalog", "--keys"))["keys"]}
        self.assertEqual(keys["route"]["fields"], {"method": "string", "pattern": "string"})
        self.assertEqual(keys["term"]["scope"], "organization")
        self.examples()
        text = self.cli("get", "term", "--key", "code=borrador", "--text")
        self.assertIn("Presupuesto pendiente de envío", text)
        self.assertIn("Fuente · Glosario v1", text)
        args = ["get", "route", "--key", "pattern=/drafts", "--key", "method=GET", "--repo"]
        found = json.loads(self.cli(*args, "acme/web"))
        self.assertEqual((found["status"], found["item"]["revision"]), ("found", 2))
        self.assertEqual(json.loads(self.cli(*args, "acme/internal"))["status"], "not_found")

    def test_typed_input_and_visibility(self):
        row = self.add("sample", "Sample", "test", number=0, flag=False)
        def read():
            return json.loads(self.cli("get", "sample", "--stdin", data='{"number":0,"flag":false}'))
        before = read()
        self.assertIsNone(before["item"])
        confirmed = self.verify(row)
        self.assertEqual(read()["item"]["id"], row["id"])
        self.verify(confirmed, "withdrawn")
        self.assertEqual(read(), before)

    def test_invalid_key_access_and_outage(self):
        for args in [("term", "--key", "code=x", "--key", "code=y"),
                     ("route", "--key", "method=POST", "--repo", "a"),
                     ("term", "--key", "code=x", "--repo", "a"),
                     ("sample", "--key", "flag=false", "--key", "number=0"),
                     ("term", "--stdin")]:
            error = self.cli("get", *args, data='{"code":"x","code":"y"}', code=2)
            self.assertEqual(json.loads(error)["status"], "error")
        self.cli("--project", "elsewhere", "get", "term", "--key", "code=x", code=2)
        self.service.terminate()
        self.service.wait(timeout=6)
        result = self.cli("get", "term", "--key", "code=x", code=1)
        self.assertEqual(json.loads(result)["status"], "unavailable")

    def test_mismatched_response_and_control_codes(self):
        valid = dict(id=str(uuid4()), revision=2, version=2, title="Term", source="Glossary",
                     type="term", owner="Product", practice="writing", scope="organization",
                     state="confirmed", repository=None, key={"code": "A"}, values={"code": "A"})

        class Fake:
            item = valid
            def get(self, *args):
                return dict(schema=2, version=2, project="lab", item=self.item)

        reader = Fake()
        def read(project="lab"):
            return lookup(reader, project, "term", {"code": "A"}, None)
        self.assertEqual(read()["status"], "found")
        with self.assertRaises(ValueError):
            read("wrong")
        for field in valid:
            reader.item = {k: v for k, v in valid.items() if k != field}
            with self.subTest(missing=field), self.assertRaises(ValueError):
                read()
        for change in [dict(scope="repository"), dict(repository="elsewhere"), dict(id="broken"), dict(reading=str(uuid4())),
                       dict(values={"code": "B"}), dict(revision=True), dict(version=3), dict(source=" ")]:
            reader.item = dict(valid, **change)
            with self.subTest(change=change), self.assertRaises(ValueError):
                read()
        reader.item = dict(valid, key={"code": 0}, values={"code": False})
        with self.assertRaises(ValueError):
            lookup(reader, "lab", "term", {"code": 0}, None)
        line = summary(dict(title="Term\x1b[2J", type="term", revision=2, values={},
                            repository=None, source="Example\nFake"))
        self.assertNotIn("\x1b", line)
        self.assertEqual(len(line.splitlines()), 3)

    def single_examples(self):
        self.verify(self.add("inventory", "Inventario", "Revisión 18", repo="acme/web"))
        self.verify(self.add("overview", "Síntesis", "Informe de investigación"))

    def test_explicit_single_by_scope(self):
        keys = {k["type"]: k for k in json.loads(self.cli("catalog", "--keys"))["keys"]}
        self.assertEqual(keys["inventory"]["origin"], "derived")
        self.assertEqual(keys["inventory"]["cardinality"], "one")
        self.assertEqual(keys["term"]["cardinality"], "many")
        self.assertNotIn("origin", keys["term"])
        self.single_examples()
        summary = self.cli("get", "overview", "--single", "--text")
        self.assertIn("Una ficha por organización · Origen declarado · reported", summary)
        args = ["get", "inventory", "--single", "--repo"]
        data = json.loads(self.cli(*args, "acme/web"))
        self.assertEqual(data["item"]["cardinality"], "one")
        self.assertEqual(data["item"]["key"], {})
        self.assertEqual(json.loads(self.cli(*args, "other"))["status"], "not_found")

    def test_no_implicit_single_or_scope(self):
        for args in [("term", "--single"), ("inventory", "--single"),
                     ("overview", "--single", "--repo", "a"), ("overview", "--stdin"),
                     ("overview", "--single", "--key", "x=y"), ("overview",)]:
            with self.subTest(args=args):
                self.cli("get", *args, data="{}", code=2)

    def test_single_requires_explicit_response(self):
        class Fake:
            def get(self, *args):
                item = dict(id=str(uuid4()), revision=2, version=2, title="Term", source="Glossary",
                            type="overview", owner="Product", practice="writing", scope="organization",
                            state="confirmed", repository=None, key={}, values={})
                return dict(schema=2, version=2, project="lab", item=item)
        with self.assertRaises(ValueError):
            lookup(Fake(), "lab", "overview", {}, None)
