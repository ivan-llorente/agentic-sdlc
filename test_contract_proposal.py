"""Public examples for a proposed service. All identities and attestations are fixtures."""
import ast
from dataclasses import replace
import hashlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import test_contract_producer as existing
from test_contract_producer import encode, profile, spec
from contract_domain import Document, Inventory, Operation, Practice
from contract_proposal import Mainline, Proposal, Review, Target, compare_main
from proposal_application import compare
from proposal_domain import Design, Observation


TARGET = Target("test", "drafting", "org/web", "public.json")
PROFILE = encode(profile() | dict(sources=[TARGET.source]))


def contract():
    doc = spec()
    doc["paths"]["/drafts"].update(spec("post")["paths"]["/drafts"])
    return doc


def proposal():
    return Proposal(TARGET, "v1", "design meeting", PROFILE, encode(contract()))


class Domain(unittest.TestCase):
    def setUp(self):
        self.doc = Document(TARGET.source, "f"*64, (Operation("GET", "/drafts"),))
        self.design = Design(TARGET, "1", "workshop", "a"*64, self.doc)
        self.mainline = Mainline(TARGET, "b"*40, "operator")

    def test_imports_point_inward(self):
        for module in ("proposal_domain.py", "proposal_application.py"):
            code = Path(__file__).with_name(module).read_text()
            for node in ast.walk(ast.parse(code)):
                if isinstance(node, ast.Import):
                    self.assertLessEqual({x.name for x in node.names}, {"hashlib", "re"})
                if isinstance(node, ast.ImportFrom):
                    self.assertIn(node.module, {"dataclasses", "typing", "contract_domain", "contract_application",
                                                "proposal_domain"})

    def test_unrelated_or_incomplete_evidence(self):
        reader = Mock()
        for change in (dict(project="elsewhere"), dict(service="other"), dict(repository="org/another"),
                       dict(source="different.json")):
            with self.assertRaises(ValueError):
                compare(self.design, replace(self.mainline, target=replace(TARGET, **change)), reader)
        for review in (Review("c"*64, "person", "accepted"), True, {"accepted": True}):
            with self.assertRaises(ValueError):
                compare(self.design, self.mainline, reader, review)
        reader.observe.assert_not_called()
        for change in (dict(source="foreign"), dict(digest=""), dict(operations=()),
                       dict(operations=self.doc.operations * 2)):
            with self.assertRaises(ValueError):
                Observation(self.mainline, replace(self.doc, **change))
        for change in (dict(commit="HEAD"), dict(commit="a"*7), dict(verified_by="")):
            with self.assertRaises(ValueError):
                replace(self.mainline, **change)

    def test_port_rejects_another_commit_or_contradictory_evidence(self):
        reader = Mock()
        reader.observe.return_value = Observation(self.mainline, self.doc)
        result = compare(self.design, self.mainline, reader)
        self.assertTrue(result.same_document)
        self.assertEqual(result.status, "pending")
        reader.observe.assert_called_once_with(self.mainline)
        conflicting = replace(self.doc, operations=(Operation("GET", "/conflict"),))
        for reply in (None, self.doc, Observation(replace(self.mainline, commit="c"*40), self.doc),
                      Observation(self.mainline, conflicting)):
            reader.observe.return_value = reply
            with self.assertRaises(ValueError):
                compare(self.design, self.mainline, reader)

    def test_inventory_design_and_observation_share_operation_invariants(self):
        practice = Practice("web", "index", TARGET.repository, (TARGET.source,),
                            "api", "repo", "verb", "uri", 5)
        first = Operation("GET", "/drafts/{id}")
        for ops in ((first, first), (first, Operation("GET", "/drafts/{name}")),
                    (first, Operation("POST", "/drafts/{name}")), [first], (None,)):
            doc = replace(self.doc, operations=ops)
            with self.subTest(ops=ops):
                with self.assertRaises(ValueError):
                    Inventory(practice, (doc,))
                with self.assertRaises(ValueError):
                    replace(self.design, document=doc)
                with self.assertRaises(ValueError):
                    Observation(self.mainline, doc)
        valid = replace(self.doc, operations=(first, Operation("POST", first.path)))
        self.assertEqual(Inventory(practice, (valid,)).documents, (Observation(self.mainline, valid).document,))

    def test_port_cannot_pass_conflicting_templates(self):
        class AmbiguousReader:
            def observe(self, mainline):
                return Observation(mainline, Document(mainline.target.source, "a"*64, (
                    Operation("GET", "/drafts/{id}"), Operation("GET", "/drafts/{name}"))))
        with self.assertRaisesRegex(ValueError, "ambiguous path templates"):
            compare(self.design, self.mainline, AmbiguousReader())

    def test_operation_title_limit_and_invalid_paths(self):
        longest = "/" + "a"*135
        self.assertEqual(len(Operation("GET", longest).title), 140)
        for path in (longest+"a", None, "/drafts/{id", "/drafts/{}", "/drafts/{a/b}", "/drafts?x"):
            with self.assertRaises(ValueError):
                Operation("GET", path)


class Drafts(unittest.TestCase):
    def test_no_repository_needed_and_review_never_follows_a_change(self):
        with patch("subprocess.run", side_effect=AssertionError), patch("socket.socket", side_effect=AssertionError):
            draft = proposal()
            review = Review(draft.design.proposal_id, "person", "accepted")
            self.assertEqual(draft.design.document.digest, hashlib.sha256(draft.content).hexdigest())
            self.assertEqual(proposal().design.status(review), "accepted")
            self.assertEqual(TARGET, draft.design.target)
            for change in (dict(revision="v2"), dict(origin="other"), dict(content=draft.content+b" "),
                           dict(profile=PROFILE+b" "), dict(target=replace(TARGET, project="test2")),
                           dict(target=replace(TARGET, service="test2")),
                           dict(target=replace(TARGET, repository="org/other"),
                                profile=PROFILE.replace(b"org/web", b"org/other")),
                           dict(target=replace(TARGET, source="other.json"),
                                profile=PROFILE.replace(b"public.json", b"other.json"))):
                new = replace(draft, **change)
                self.assertEqual(new.design.status(None), "pending")
                with self.assertRaises(ValueError):
                    new.design.status(review)

    def test_refuse_ambiguous_documents_and_implicit_authority(self):
        draft = proposal()
        for change in (dict(profile=encode(profile())), dict(profile=PROFILE.replace(b"org/web", b"org/other")),
                       dict(profile=PROFILE.replace(b"openapi-json/1", b"run.py")),
                       dict(profile=PROFILE + b" "*65536), dict(content=draft.content + b" "*1048576),
                       dict(origin=" "), dict(revision=True), dict(content=b'{"paths":{},"paths":{}}'),
                       dict(content=encode(spec() | dict(paths={}))),
                       dict(content=encode(spec() | dict(paths={"/x":{"$ref":"do-not-resolve"}}))),
                       dict(content=bytearray(draft.content)), dict(target=replace(TARGET, source="../a"),
                                                                 profile=PROFILE.replace(b"public.json", b"../a"))):
            with self.assertRaises(ValueError):
                replace(draft, **change)
        for actor, decision in (("x", True), ("x", "received"), (" ", "accepted"), ("x", "pending")):
            with self.assertRaises(ValueError):
                Review(draft.design.proposal_id, actor, decision)


class Pinned(existing.GitFixture, unittest.TestCase):
    def test_each_commit_compared_to_the_same_design(self):
        draft = proposal()
        review = Review(draft.design.proposal_id, "person", "accepted")
        first = self.commit(draft.content, spec("head"))
        partial = self.commit(spec(), spec("post"))  # POST outside the profile cannot fill the gap.
        expanded = contract()
        expanded["paths"].update(spec("get", "/extra")["paths"])
        added = self.commit(expanded, spec())
        modified = self.commit(contract() | dict(info={"title":"New", "version":"2"}), spec())
        (self.root / TARGET.source).write_text("dirty")
        def read(commit, decision=review):
            return compare_main(draft, self.root, mainline=Mainline(TARGET, commit, "operator"), review=decision)
        match = read(first)
        self.assertTrue(match.same_document and match.same_operations)
        self.assertEqual(match, read(first))
        self.assertEqual(match.observed.mainline.commit, first)
        self.assertEqual(match.status, "accepted")
        self.assertEqual(read(first, None).status, "pending")
        self.assertEqual(read(first, replace(review, decision="rejected")).status, "rejected")
        self.assertEqual(read(partial).missing, (Operation("POST", "/drafts"),))
        self.assertEqual(read(added).additional, (Operation("GET", "/extra"),))
        self.assertTrue(read(modified).same_operations)
        self.assertFalse(read(modified).same_document)
        for bad in ("0"*40, self.commit(b"{", spec()), self.commit(spec() | dict(paths={}), spec())):
            with self.assertRaises(ValueError):
                read(bad)
        with self.assertRaises(ValueError):
            read(first, replace(review, proposal_id="a"*64))


class NewService(unittest.TestCase):
    def test_only_the_separately_authorized_reading_reaches_the_brain(self):
        case = existing.Consumption()
        self.addCleanup(case.doCleanups)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        case.root = Path(folder.name) / "service"
        case.start_brain()
        query = encode(dict(types=["route"], repositories=[TARGET.repository], limit=10))
        def items():
            return case.command("find", "--stdin", data=query)["items"]
        draft = proposal()
        review = Review(draft.design.proposal_id, "person", "accepted")
        self.assertFalse(case.root.exists())
        self.assertEqual(items(), [])
        case.create_service()
        case.git("branch", "-M", "main")
        sha = case.commit(spec(), spec("post"))
        main = Mainline(TARGET, sha, "operator")
        result = compare_main(draft, case.root, mainline=main, review=review)
        self.assertEqual(result.missing, (Operation("POST", "/drafts"),))
        batch = case.read(profile=PROFILE, revision=sha)
        self.assertEqual(items(), [])
        self.assertEqual(case.t.cli("readings")["readings"], [])
        case.send(batch)
        before = items()
        self.assertEqual([(i["title"], i["source_revision"]) for i in before], [("GET /drafts", sha)])
        broken = case.commit(b"invalid", spec())
        with self.assertRaises(ValueError):
            compare_main(draft, case.root, mainline=replace(main, commit=broken), review=review)
        self.assertEqual(items(), before)
