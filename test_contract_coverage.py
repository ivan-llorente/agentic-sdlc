"""One private host, a real local service and a manifest independent of the tested profile."""
from dataclasses import replace
from hashlib import sha256
from http.client import HTTPConnection
import json
import secrets
import unittest
from uuid import uuid4

from contract_coverage import IntegrationTarget, Scope, assess, assess_use
from contract_coverage_domain import Claim, ContractUse, Coverage, decide_use, reconcile
from contract_producer import _encode
from sync_domain import Mark
import test_contract_producer as fixtures
from test_contract_producer import encode, profile, spec


class Evidence(unittest.TestCase):
    def test_empty_inventory_and_all_three_integration_marks(self):
        scope = Scope("test", "org/web", "contracts", "interfaces", "route", "a"*40)
        target = IntegrationTarget(scope.repository, scope.revision, 3)
        full = Coverage("verified", True, "complete", 0)
        observed = Mark(scope.revision, 3)
        self.assertTrue(decide_use(full, scope, target, observed, 3).for_integration)
        for mark, guard in [(observed, 1), (Mark(scope.revision, 4), 3), (Mark("b"*40, 3), 3)]:
            self.assertEqual(decide_use(full, scope, target, mark, guard), ContractUse(full, "mismatch"))
        for mark, guard in [(None, 3), (observed, None), (observed, True), (Mark("invalid", 3), 3)]:
            self.assertEqual(decide_use(full, scope, target, mark, guard), ContractUse(full))

    def test_only_unique_attributed_operations_are_witnesses(self):
        item = Claim(("GET", "/x"), "source", "api", "commit", "id", "instant", 2)
        def compare(*observations):
            return reconcile("verified", "api", "id", {item}, observations, False)
        self.assertTrue(compare(item).complete)
        self.assertEqual(compare(item, item), Coverage("verified", True, "mismatch", 1))
        for field in ("source", "producer", "revision", "reading", "received_at", "version"):
            self.assertEqual(compare(replace(item, **{field: "different"})).witnesses, 0)
        self.assertFalse(Coverage("unverified", True, "complete", 1).complete)


class CoverageAtCommit(fixtures.GitFixture, unittest.TestCase):
    start_brain = fixtures.Consumption.start_brain
    post = fixtures.Consumption.post
    command = fixtures.Consumption.command

    def setUp(self):
        super().setUp()
        self.start_brain()
        self.scope = Scope("test", "org/web", "contracts", "interfaces", "route", self.head)
        self.expected = self.manifest()

    def manifest(self):
        return tuple((name, sha256((self.root / name).read_bytes()).hexdigest())
                     for name in ("other.json", "public.json"))

    def sync(self):
        conn = HTTPConnection("127.0.0.1", self.t.cfg["port"], timeout=8)
        try:
            conn.request("GET", "/v2/sync?repository=org%2Fweb&producer=contracts&type=route",
                         headers={"Authorization": "Bearer " + self.t.cfg["token"]})
            response = conn.getresponse()
            self.assertEqual(response.status, 200)
            return response.read()
        finally:
            conn.close()

    def submit(self, prepared):
        token = secrets.token_urlsafe(32)
        grant = dict(token_sha256=sha256(token.encode()).hexdigest(), digest=sha256(prepared.snapshot).hexdigest(),
                     repository="org/web", producer=json.loads(prepared.snapshot)["producer"], type="route")
        (self.t.data/"derived.json").write_bytes(encode(dict(project="test", grants=[grant])))
        receipt = self.command("snapshot", data=prepared.snapshot, token=token)
        replay = self.command("snapshot", data=prepared.snapshot, token=token)
        self.assertEqual(replay, dict(receipt, replayed=True))
        return encode(receipt)

    def inputs(self, *, limit=5, integration_generation=None, **changes):
        config = encode(dict(profile(), reads=dict(type="route", limit=limit), **changes))
        prepared = self.read(profile=config, integration_generation=integration_generation)
        receipt = self.submit(prepared)
        return dict(scope=self.scope, expected=self.expected, prepared=prepared, profile=config,
                    receipt=receipt, sync=self.sync(), result=encode(self.command("find", "--stdin", data=prepared.query)))

    def integrate(self, target):
        self.post("integrations", version=2, request_id=f"step-{target.generation}", source="fixture",
                  repository=target.repository, source_revision=target.revision, generation=target.generation - 1)

    def test_advance_and_return_to_same_commit_preserve_only_history(self):
        a = IntegrationTarget("org/web", self.head, 1)
        self.integrate(a)
        args = self.inputs(integration_generation=1)
        full = assess(**args)
        verified = assess_use(**args, target=a)
        self.assertEqual(verified, ContractUse(full, "verified"))
        self.assertTrue(verified.for_history and verified.for_integration)
        b = replace(a, revision=self.commit(spec(), spec("put")), generation=2)
        returned = replace(a, generation=3)
        for target in (b, returned):
            self.integrate(target)
            now = dict(args, sync=self.sync())
            self.assertEqual(assess(**now), full)
            for requested in (target, a):
                decision = assess_use(**now, target=requested)
                self.assertEqual(decision, ContractUse(full, "mismatch"))
                self.assertTrue(decision.for_history)
                self.assertFalse(decision.for_integration)
            self.assertEqual(assess_use(**args, target=target), ContractUse(full, "mismatch"))

        # A new reading (generation 2) is conditioned on the return to A (integration 3).
        prepared = self.read(profile=args["profile"], request_id="refresh", generation=1,
                             previous_report=args["prepared"].report, integration_generation=3)
        receipt = self.submit(prepared)
        fresh = dict(args, prepared=prepared, receipt=receipt, sync=self.sync(),
                     result=encode(self.command("find", "--stdin", data=prepared.query)))
        self.assertTrue(assess_use(**fresh, target=returned).for_integration)
        self.assertFalse(assess_use(**fresh, target=a).for_integration)
        self.assertFalse(assess_use(**dict(args, sync=fresh["sync"]), target=returned).for_history)

    def test_invalid_missing_or_different_host_target_and_incomplete_evidence(self):
        target = IntegrationTarget("org/web", self.head, 1)
        self.integrate(target)
        args = self.inputs(integration_generation=1)
        full = assess(**args)
        self.assertEqual(assess_use(**args), ContractUse(full))
        invalid = [None, {}, replace(target, repository=""), replace(target, revision="private-name"),
                   replace(target, revision="0"*40), replace(target, generation=True),
                   replace(target, generation=0), replace(target, generation=2**53)]
        for reference in invalid:
            self.assertEqual(assess_use(**args, target=reference), ContractUse(full))
        for reference in (replace(target, repository="private-name"), replace(target, revision="b"*40),
                          replace(target, generation=2)):
            decision = assess_use(**args, target=reference)
            self.assertEqual(decision, ContractUse(full, "mismatch"))
            self.assertNotIn("private-name", repr((decision, reference)))
        state = json.loads(args["sync"])
        for change in (dict(expected=None), dict(receipt=None), dict(result=None),
                       dict(sync=encode(dict(state, integration=None))),
                       dict(sync=encode(dict(state, reading=dict(state["reading"], generation=2))))):
            evidence = args | change
            decision = assess_use(**evidence, target=target)
            self.assertEqual(decision, ContractUse(assess(**evidence)))
            self.assertFalse(decision.for_history or decision.for_integration)

    def test_unguarded_reading_without_then_with_matching_integration(self):
        args = self.inputs()
        target = IntegrationTarget("org/web", self.head, 1)
        full = assess(**args)
        self.assertTrue(full.complete)
        self.assertEqual(assess_use(**args, target=target), ContractUse(full))
        self.integrate(target)
        self.assertEqual(assess_use(**dict(args, sync=self.sync()), target=target), ContractUse(full))

    def test_truncated_query_blocks_both_uses_even_with_matching_integration(self):
        target = IntegrationTarget("org/web", self.head, 1)
        self.integrate(target)
        args = self.inputs(integration_generation=1, limit=1)
        decision = assess_use(**args, target=target)
        self.assertEqual(decision, ContractUse(Coverage("verified", True, "truncated", 1)))
        self.assertFalse(decision.for_history or decision.for_integration)

    def test_exact_inventory_replay_and_missing_or_wrong_independent_evidence(self):
        args = self.inputs()
        full = Coverage("verified", True, "complete", 2)
        self.assertEqual(assess(**args), full)
        self.assertTrue(full.complete)
        replay = encode(dict(json.loads(args["receipt"]), replayed=True))
        self.assertEqual(assess(**dict(args, receipt=replay, expected=self.expected[::-1])), full)
        for expected in [None, (), self.expected[:1]*2, (("secret.json", "bad"),)]:
            check = assess(**dict(args, expected=expected))
            self.assertEqual(check, replace(full, inventory="unverified"))
            self.assertFalse(check.complete)
        for pair in [("secret.json", "1"*64), ("other.json", "2"*64)]:
            check = assess(**dict(args, expected=(pair, self.expected[1])))
            self.assertEqual(check, replace(full, inventory="mismatch"))
            self.assertNotIn("secret", repr(check))

    def test_missing_document_despite_end_of_results(self):
        args = self.inputs(sources=["public.json"])
        self.assertFalse(json.loads(args["result"])["more"])
        self.assertEqual(assess(**args), Coverage("mismatch", True, "complete", 1))

    def test_another_document_even_with_same_bytes_and_count(self):
        (self.root/"substitute.json").write_bytes((self.root/"other.json").read_bytes())
        self.head = self.commit(spec(), spec("post", version="3.0.3"))
        self.scope = replace(self.scope, revision=self.head)
        args = self.inputs(sources=["public.json", "substitute.json"])
        self.assertEqual(assess(**args), Coverage("mismatch", True, "complete", 2))

    def test_truncation_and_invalid_witness_before_counting(self):
        args = self.inputs(limit=1)
        self.assertEqual(assess(**args), Coverage("verified", True, "truncated", 1))
        result = json.loads(args["result"])
        item, = result["items"]
        for change in (dict(source="elsewhere"), dict(reading=str(uuid4())), dict(producer="another"),
                       dict(received_at="2024-01-01T00:00:00Z"), dict(version=1), dict(source_revision="a"*40)):
            page = encode(dict(result, items=[item | change]))
            self.assertEqual(assess(**dict(args, result=page)), Coverage("verified", True, "mismatch", 0))

    def test_different_set_duplicates_wrong_query_and_unverifiable_results(self):
        args = self.inputs()
        result = json.loads(args["result"])
        first, second = result["items"]
        other = dict(first, title="PUT /drafts", key=dict(first["key"], method="PUT"),
                     values=dict(first["values"], method="PUT"), source="public.json · paths · PUT /drafts")
        for changed in [other, dict(second, id=first["id"])]:
            page = encode(dict(result, items=[changed, second]))
            self.assertEqual(assess(**dict(args, result=page)), Coverage("verified", True, "mismatch", 1))
        for change in [dict(items=[first, first]), dict(items=[second, first]), dict(version=3),
                       dict(items=[dict(first, key={}), second]), dict(query=dict(result["query"], limit=1)),
                       dict(project="other"), dict(more=0), dict(items=[{}])]:
            self.assertEqual(assess(**dict(args, result=encode(result | change))), Coverage("verified", True))

    def test_other_producer_neither_adds_nor_substitutes_a_witness(self):
        (self.root/"third.json").write_bytes(encode(spec("put")))
        self.head = self.commit(spec(), spec("post", version="3.0.3"))
        self.scope = replace(self.scope, revision=self.head)
        other = self.read(profile=encode(dict(profile(), producer="other", sources=["third.json"])), request_id="other")
        self.submit(other)
        args = self.inputs()
        result = json.loads(args["result"])
        self.assertEqual(len(result["items"]), 3)
        self.assertEqual(assess(**args), Coverage("verified", True, "complete", 2))
        next(i for i in result["items"] if i["producer"] == "other")["title"] = "Other translator"
        self.assertEqual(assess(**dict(args, result=encode(result))), Coverage("verified", True, "complete", 2))
        result["items"].remove(next(i for i in result["items"] if i["producer"] == "contracts"))
        self.assertEqual(assess(**dict(args, result=encode(result))), Coverage("verified", True, "mismatch", 1))

    def test_foreign_catalog_key_does_not_require_openapi_syntax(self):
        config = encode(dict(profile(), producer="other", sources=["public.json"]))
        other = self.read(profile=config, request_id="other")
        batch = json.loads(other.snapshot)
        item, = batch["items"]
        item.update(title="Another operation", source="Another operation")
        item["values"].update(method="CONNECT", path="/stream")
        self.submit(replace(other, snapshot=_encode(batch)))
        args = self.inputs()
        self.assertEqual(assess(**args), Coverage("verified", True, "complete", 2))
        page = json.loads(args["result"])
        foreign, = [i for i in page["items"] if i["producer"] == "other"]
        own = [i for i in page["items"] if i["producer"] == "contracts"]
        for change in (dict(reading=own[0]["reading"]), dict(key=own[0]["key"], values=own[0]["values"])):
            changed = [i | change if i is foreign else i for i in page["items"]]
            result = encode(dict(page, items=changed))
            self.assertEqual(assess(**dict(args, result=result)), Coverage("verified", True, "mismatch", 2))

        config = encode(dict(profile(), reads=dict(type="route", limit=2)))
        prepared = self.read(profile=config)
        self.assertEqual(prepared.snapshot, args["prepared"].snapshot)
        short = dict(args, prepared=prepared, profile=config)
        response = self.command("find", "--stdin", data=prepared.query)
        count = sum(i["producer"] == "contracts" for i in response["items"])
        self.assertEqual(assess(**dict(short, result=encode(response))), Coverage("verified", True, "truncated", count))

        # UUID order varies. Keep the foreign member in this simulated short page.
        page.update(query=json.loads(prepared.query), limit=2, more=True)
        page["items"].remove(own[-1])
        self.assertEqual(assess(**dict(short, result=encode(page))), Coverage("verified", True, "truncated", 1))
        foreign.update(key=own[-1]["key"], values=own[-1]["values"])
        self.assertEqual(assess(**dict(short, result=encode(page))), Coverage("verified", True, "mismatch", 1))

    def test_wrong_scope_versions_report_and_snapshot(self):
        args = self.inputs()
        prepared = args["prepared"]
        for field in vars(self.scope):
            self.assertEqual(assess(**dict(args, scope=replace(self.scope, **{field: "a"*40}))), Coverage())
        report = json.loads(prepared.report)
        for change in [dict(version=3), dict(count=True), dict(generation=False), dict(request_id="other"),
                       dict(snapshot_sha256="a"*64), dict(profile_sha256="a"*64), dict(empty_sources=["other.json"]),
                       dict(documents=report["documents"][:1]*2), dict(scope=dict(report["scope"], practice="other"))]:
            bad = replace(prepared, report=encode(report | change))
            self.assertEqual(assess(**dict(args, prepared=bad)), Coverage())
        for data in [replace(prepared, query=b"{}"), replace(prepared, snapshot=prepared.snapshot+b" "),
                     replace(prepared, report=b'{"secret":1,"secret":2}'), None]:
            self.assertEqual(assess(**dict(args, prepared=data)), Coverage())

    def test_receipt_requires_matching_reading_including_generation_and_digest(self):
        args = self.inputs()
        state = json.loads(args["sync"])
        receipt = json.loads(args["receipt"])
        for field, value in [("generation", 2), ("id", str(uuid4())), ("source_revision", "a"*40),
                             ("count", 1), ("snapshot_sha256", "0"*64)]:
            bad = encode(dict(state, reading=state["reading"] | {field:value}))
            self.assertEqual(assess(**dict(args, sync=bad)), Coverage("verified"))
        for field, value in [("id", str(uuid4())), ("generation", True), ("version", 1), ("request_id", "x")]:
            bad = encode(dict(receipt, receipt=receipt["receipt"] | {field:value}))
            self.assertEqual(assess(**dict(args, receipt=bad)), Coverage("verified"))
        for bad in [None, b"{}", encode(dict(state, reading=None)), encode(dict(state, scope={}))]:
            self.assertEqual(assess(**dict(args, sync=bad)), Coverage("verified"))

    def test_guarded_reading_and_independent_integration_history(self):
        self.post("integrations", version=2, request_id="integrate", source="fixture",
                  repository="org/web", source_revision=self.head, generation=0)
        prepared = self.read(integration_generation=1)
        receipt = self.submit(prepared)
        args = dict(scope=self.scope, expected=self.expected, prepared=prepared, profile=encode(profile()),
                    receipt=receipt, sync=self.sync(), result=encode(self.command("find", "--stdin", data=prepared.query)))
        self.assertTrue(assess(**args).attributed)
        state = json.loads(args["sync"])
        for integration in [None, dict(source_revision="another", generation=1)]:
            broken = encode(dict(state, integration=integration))
            self.assertFalse(assess(**dict(args, sync=broken)).attributed)
        self.post("integrations", version=2, request_id="advance", source="fixture",
                  repository="org/web", source_revision=self.commit(spec(), spec("put")), generation=1)
        self.assertEqual(assess(**dict(args, sync=self.sync())), assess(**args))

    def test_confirmed_empty_replaces_previous_reading_and_old_receipt_no_longer_suffices(self):
        old = self.inputs()
        empty = dict(spec(), paths={})
        revision = self.commit(empty, empty)
        prepared = self.read(profile=old["profile"], revision=revision, request_id="next", generation=1,
                             previous_report=old["prepared"].report, allow_empty=True)
        receipt = self.submit(prepared)
        state = self.sync()
        page = encode(self.command("find", "--stdin", data=prepared.query))
        args = dict(old, scope=replace(self.scope, revision=revision), expected=self.manifest(),
                    prepared=prepared, receipt=receipt, sync=state, result=page)
        self.assertEqual(assess(**args), Coverage("verified", True, "complete", 0))
        self.assertEqual(assess(**dict(old, sync=state)), Coverage("verified"))
        self.assertEqual(assess(**dict(old, result=page)), Coverage("verified", True, "mismatch", 0))
        for change in [dict(sync=None), dict(receipt=None), dict(result=None), dict(expected=None)]:
            self.assertFalse(assess(**(args | change)).complete)
