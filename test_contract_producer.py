"""Existing HTTP service at an exact Git revision. Integration uses the sibling Brain."""
import ast
import hashlib
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile
import unittest

from contract_application import collect
from contract_domain import Document, Operation, Practice
from contract_producer import prepare
import test_flow


def encode(data):
    return json.dumps(data).encode()


def profile():
    return dict(schema=1, practice="interfaces", repository="org/web", producer="contracts",
                sources=["public.json", "other.json"], translator="openapi-json/1",
                sends=dict(type="route", repository="repo", method="method", path="path"),
                reads=dict(type="route", limit=1))


def concept():
    return dict(id="route", label="Operation", description="Observed operation", origin="derived",
                identity=dict(owner="Platform", practice="interfaces", scope="repository",
                              repository_field="repo", fields=["method", "path"]),
                properties=[dict(id=k, label=k, primitive="string", required=True) for k in ("method","path","repo")])


def spec(verb="get", path="/drafts", version="3.1.1"):
    action = dict(responses={"200":dict(description="OK")})
    return dict(openapi=version, info=dict(title="Examples", version="1"), paths={path:{verb:action}})


class Boundaries(unittest.TestCase):
    def test_domain_and_use_case_do_not_access_git_json_or_network(self):
        for module in ("contract_domain.py", "contract_application.py"):
            code = Path(__file__).with_name(module).read_text()
            for node in ast.walk(ast.parse(code)):
                if isinstance(node, ast.Import):
                    self.assertEqual([x.name for x in node.names], ["re"])
                if isinstance(node, ast.ImportFrom):
                    self.assertIn(node.module, {"dataclasses", "typing", "contract_domain"})

    def test_refuse_missing_misattributed_or_duplicate_operations(self):
        p = Practice("web", "index", "repo", ("a", "b"), "api", "repo", "verb", "uri", 5)
        class TestReader:
            def read(self, source, revision):
                return Document(source, "evidence", (Operation("GET","/example"),))
        with self.assertRaises(ValueError):
            collect(p, "v", TestReader())
        class WrongSource:
            def read(self, source, revision):
                return Document("other", "evidence", ())
        with self.assertRaises(ValueError):
            collect(p, "v", WrongSource(), allow_empty=True)


class GitFixture:
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name) / "service"
        self.create_service()
        self.catalog = dict(project="test", schema=2, version=2, concepts=[concept()],
                            capabilities=dict(find=True, derived_readings=True))

    def create_service(self):
        self.root.mkdir()
        self.git("init", "-q")
        self.git("config", "user.name", "Example")
        self.git("config", "user.email", "test@example.org")
        self.head = self.commit(spec(), spec("post", version="3.0.3"))

    def git(self, *args):
        return subprocess.check_output(["git", "-C", self.root, *args], text=True).strip()

    def commit(self, public, other):
        for path, data in zip(("public.json", "other.json"), (public, other)):
            (self.root / path).write_bytes(data if isinstance(data, bytes) else encode(data))
        self.git("add", ".")
        self.git("commit", "-qm", "contracts", "--allow-empty")
        return self.git("rev-parse","HEAD")

    def read(self, **args):
        values = dict(root=self.root, profile=encode(profile()), catalog=encode(self.catalog), project="test",
                      repository="org/web", revision=self.head, request_id="intent", generation=0)
        return prepare(**(values|args))


class Documents(GitFixture, unittest.TestCase):
    def test_report_and_batch_are_pinned_to_blobs(self):
        web = self.read()
        self.commit(spec("delete"), spec("head"))
        (self.root/"public.json").write_text("dirty")
        self.assertEqual(self.read(), web)
        self.assertEqual(self.git("status","--short"), "M public.json")
        report = json.loads(web.report)
        self.assertEqual(report["count"], 2)
        self.assertEqual(report["snapshot_sha256"], hashlib.sha256(web.snapshot).hexdigest())
        self.assertEqual(report["documents"][0]["sha256"], hashlib.sha256(encode(spec())).hexdigest())
        self.assertEqual(json.loads(web.query), dict(types=["route"], repositories=["org/web"], limit=1))

    def test_invalid_contracts_fail_closed_even_with_explicit_empty_review(self):
        for broken in [b"bad", b'{"a":1,"a":2}', spec() | {"paths":{},"openapi":"3.2.0"},
                       spec("GET"), spec(path="x"), spec() | {"paths":{"/x":{}}},
                       spec() | {"paths":{"/x":{"$ref":"https://example.invalid"}}},
                       spec() | {"paths":{"/x":{"get":{}}}}, spec("post")]:
            sha = self.commit(broken, spec("post"))
            with self.subTest(case=broken), self.assertRaises(ValueError):
                self.read(revision=sha,allow_empty=True)
        huge = spec()
        huge["paths"] = {f"/{n}":spec()["paths"]["/drafts"] for n in range(600)}
        with self.assertRaises(ValueError):
            self.read(revision=self.commit(huge, spec("post")))

    def test_operation_requires_a_declared_response_even_if_extensions_exist(self):
        for value in [{"200":None}, {"200":{}}, {"bad-key":"n/a"}, {"x-test":{}},
                      {"default":{"$ref":" "}}, {"200":{"description":""}}, {"600":{"description":"ok"}}]:
            data = spec()
            data["paths"]["/drafts"]["get"]["responses"] = value
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.read(revision=self.commit(data, spec("post")), allow_empty=True)
        for value in [{"2XX":{"description":"ok"},"x-test":{}}, {"default":{"$ref":"missing.json"}}]:
            data = spec()
            data["paths"]["/drafts"]["get"]["responses"] = value
            report = self.read(revision=self.commit(data, spec("post"))).report
            self.assertEqual(json.loads(report)["count"], 2)

    def test_an_empty_document_requires_review_even_when_another_document_has_operations(self):
        old = self.read()
        params = dict(revision=self.commit(spec() | dict(paths={}), spec("post")),
                      request_id="partial", generation=1, previous_report=old.report)
        with self.assertRaises(ValueError):
            self.read(**params)
        report = json.loads(self.read(**params,allow_empty=True).report)
        self.assertEqual(report["count"], 1)
        self.assertEqual(report["empty_sources"], ["public.json"])

    def test_ambiguous_path_templates_across_the_inventory(self):
        sha = self.commit(spec(path="/x/{id}"), spec(path="/x/{name}"))
        with self.assertRaises(ValueError):
            self.read(revision=sha)

    def test_parent_links_symlinks_git_expressions_and_moving_refs_are_rejected(self):
        (self.root/"link").symlink_to("public.json")
        sha = self.commit(spec(),spec("post"))
        for path in ["../public.json","/public.json","./public.json","link","*","not-found"]:
            with self.subTest(path=path), self.assertRaises(ValueError):
                self.read(profile=encode(profile() | dict(sources=[path])), revision=sha)
        for ref in ["HEAD", self.head[:7], self.head+":public.json", "0"*40]:
            with self.assertRaises(ValueError):
                self.read(revision=ref)

    def test_scope_and_catalog_are_checked_before_preparation(self):
        for args in [dict(repository="org/other"), dict(project="elsewhere"), dict(generation=True),
                     dict(profile=encode(profile() | {"translator":"custom.py"})),
                     dict(profile=encode(profile() | {"sources":[]})),
                     dict(profile=encode(profile() | {"sources":["public.json"]*2})),
                     dict(profile=encode(profile() | {"reads":{"type":"another","limit":1}})),
                     dict(catalog=encode(self.catalog|dict(concepts=[concept()|dict(origin="norm")]))),
                     dict(catalog=encode(self.catalog|dict(concepts=[])))]:
            with self.assertRaises(ValueError):
                self.read(**args)

    def test_empty_and_narrower_inventory_do_not_silently_replace_a_larger_set(self):
        old = self.read()
        empty = spec() | dict(paths={})
        sha = self.commit(empty,empty)
        params = dict(revision=sha, generation=1, request_id="empty", previous_report=old.report)
        for changed in [{}, dict(previous_report=None, allow_empty=True), dict(generation=2, allow_empty=True),
                        dict(profile=encode(profile()|dict(sources=["public.json"])), allow_empty=True)]:
            with self.assertRaises(ValueError):
                self.read(**(params|changed))
        result = self.read(**params,allow_empty=True)
        self.assertTrue(json.loads(result.report)["empty"])
        self.assertEqual(json.loads(result.snapshot)["items"], [])


class Consumption(GitFixture, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.start_brain()

    def start_brain(self):
        t = test_flow.RoundTrip()
        self.addCleanup(t.doCleanups)
        t.data = self.root.parent / "data"
        t.start()
        self.t = t
        self.post("catalog", version=1, request_id="declare", source="fixture", concepts=[concept()], relations=[])
        self.catalog = t.cli("catalog")

    def post(self, operation, **body):
        conn = HTTPConnection("127.0.0.1", self.t.cfg["port"], timeout=8)
        try:
            conn.request("POST","/v2/"+operation, encode(body),
                         {"Content-Type":"application/json","Authorization":"Bearer "+self.t.review_key})
            reply = conn.getresponse()
            self.assertEqual(reply.status,200,reply.read())
        finally:
            conn.close()

    def command(self, *args, data, token=""):
        cmd = [sys.executable, "-B", test_flow.HERE/"recall.py", "--data", self.t.data, "--project", "test", *args]
        proc = subprocess.run(cmd, input=data, capture_output=True, timeout=8,
                              env=dict(os.environ, SDLC_PRODUCER_TOKEN=token))
        self.assertEqual(proc.returncode,0,proc.stderr)
        return json.loads(proc.stdout)

    def send(self, prepared):
        # Test fixture only. In deployment a separate operator verifies sources and grants.
        report = json.loads(prepared.report)
        self.assertEqual(hashlib.sha256(prepared.snapshot).hexdigest(), report["snapshot_sha256"])
        token = secrets.token_urlsafe(32)
        grant = dict(token_sha256=hashlib.sha256(token.encode()).hexdigest(), producer="contracts",
                     type="route", repository="org/web", digest=report["snapshot_sha256"])
        (self.t.data/"derived.json").write_bytes(encode(dict(project="test", grants=[grant])))
        for again in [False, True]:
            res = self.command("snapshot",data=prepared.snapshot,token=token)
            self.assertIs(res["replayed"],again)

    def test_from_git_to_a_separate_reader_with_partial_query_and_failed_next_read(self):
        first = self.read()
        self.send(first)
        self.post("integrations", version=2, request_id="integrate", source="fixture",
                  repository="org/web", source_revision=self.head, generation=0)
        short = self.command("find","--stdin",data=first.query)
        self.assertTrue(short["more"])
        query = encode(json.loads(first.query)|dict(limit=2))
        view = self.command("find","--stdin",data=query)
        self.assertFalse(view["more"])
        self.assertEqual({(i["values"]["method"], i["values"]["path"]) for i in view["items"]},
                         {("GET","/drafts"),("POST","/drafts")})
        self.assertTrue(all(i["source"] and i["source_revision"]==self.head for i in view["items"]))
        with self.assertRaises(ValueError):
            self.read(revision=self.commit(spec(), b"broken"), request_id="broken", generation=1,
                      previous_report=first.report)
        with self.assertRaises(ValueError):
            self.read(revision=self.commit(spec() | dict(paths={}), spec("post")), request_id="partial",
                      generation=1, previous_report=first.report)
        self.assertEqual(view,self.command("find","--stdin",data=query))
        next_sha = self.commit(spec(), spec("delete"))
        self.send(self.read(revision=next_sha, generation=1, request_id="second", previous_report=first.report))
        mark, = self.t.cli("readings")["readings"]
        self.assertEqual((mark["source_revision"], mark["integrated"], mark["generation"]), (next_sha,self.head,2))
