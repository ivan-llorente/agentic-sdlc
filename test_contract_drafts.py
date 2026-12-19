"""A new client and server process can resume without the original caller or a checkout."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from contract_drafts import Citation, Decision, DraftConflict, Drafts, _envelope, _fingerprint
from contract_proposal import Mainline, Review
import test_contract_producer as existing
from test_contract_proposal import TARGET, proposal
import test_flow


class Handoff(existing.GitFixture, unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name) / "service"
        self.t = test_flow.RoundTrip()
        self.t.data = self.root.parent / "data"
        self.addCleanup(self.t.doCleanups)
        self.restart()

    def restart(self):
        self.t.doCleanups()
        self.t.start()
        self.store = Drafts(self.t.data, "test", reviewer=self.t.review_key)

    def test_resume_and_review_in_separate_processes_then_compare(self):
        def session(program):
            script = ("import sys\nfrom contract_drafts import Drafts, Decision\n"
                      "store = Drafts(sys.argv[1], 'test', reviewer=sys.stdin.read())\n" + program)
            result = subprocess.run([sys.executable, "-B", "-c", script, self.t.data],
                                    input=self.t.review_key, text=True, capture_output=True, timeout=10)
            self.assertEqual(result.returncode, 0, result.stderr)
        session("from test_contract_proposal import proposal\nstore.submit(proposal())")
        self.restart()
        session("""key, = store.ids()
item = store.get(key)
assert item.status == 'pending' and item.verdict is None
verdict = Decision(item.id, item.proposal.design.proposal_id, 'owner', 'accepted', 'Both routes required')
store.decide(item.id, verdict)""")
        self.restart()
        self.assertFalse(self.root.exists())
        key, = self.store.ids()
        saved = self.store.get(key)
        self.assertEqual(saved.proposal, proposal())
        self.assertEqual(saved.status, "accepted")
        self.assertEqual((saved.verdict.reviewer, saved.verdict.reason), ("owner", "Both routes required"))
        self.assertEqual(self.store.submit(proposal()), key)
        self.assertEqual(self.store.decide(key, saved.verdict), saved)
        self.compare(saved)
        self.assertEqual(self.t.cli("items")["items"], [])
        self.assertEqual(self.t.cli("readings")["readings"], [])
        self.assertEqual(self.t.cli("find", "drafting")["items"], [])

    def compare(self, saved):
        self.create_service()
        self.git("branch", "-M", "main")
        observation = Mainline(TARGET, self.head, "operator")
        result = saved.compare_main(self.root, mainline=observation)
        self.assertEqual(result.status, saved.status)
        self.assertEqual(result.verdict, saved.verdict)
        self.assertEqual([o.title for o in result.missing], ["POST /drafts"])
        self.assertEqual(result.additional, ())
        self.assertFalse(result.same_document or result.same_operations)
        return result

    def test_scope_and_private_roles(self):
        for token in (self.t.review_key, self.t.cfg["token"]):
            with self.assertRaises(ValueError):
                self.store.submit(replace(proposal(), origin=token))
        self.assertEqual(list(self.store.ids()), [])
        key = self.store.submit(proposal())
        with self.assertRaises(ValueError):
            self.store.decide(key, Decision(key, proposal().design.proposal_id, "owner", "accepted",
                                            self.t.review_key))
        for project, token in (("elsewhere", self.t.review_key), ("test", self.t.cfg["token"]), ("test", "bogus")):
            ordinary = Drafts(self.t.data, project, reviewer=token)
            with self.assertRaises(ValueError):
                ordinary.get(key)
            with self.assertRaises(ValueError):
                list(ordinary.ids())
        prior = self.store
        self.restart()
        with self.assertRaises(ValueError):
            prior.get(key)
        self.assertEqual(self.store.get(key).status, "pending")

    def test_rejection_and_new_versions(self):
        draft = proposal()
        key = self.store.submit(draft)
        rejected = Decision(key, draft.design.proposal_id, "reviewer", "rejected", "Needs a schema")
        self.store.decide(key, rejected)
        self.restart()
        for change in (dict(content=draft.content+b" "), dict(profile=draft.profile+b"\n"),
                       dict(origin="workshop"), dict(revision="v2"), dict(target=replace(TARGET, service="other")),
                       dict(target=replace(TARGET, source="other.json"),
                            profile=draft.profile.replace(b"public.json", b"other.json"))):
            changed = replace(draft, **change)
            other = self.store.submit(changed)
            self.assertNotEqual(other, key)
            with self.assertRaises(ValueError):
                self.store.decide(other, rejected)
            self.assertEqual(self.store.get(other).status, "pending")
        self.assertEqual(self.store.get(key).verdict, rejected)
        self.assertEqual(self.compare(self.store.get(key)).status, "rejected")
        with self.assertRaises(ValueError):
            self.store.submit(replace(draft, content=draft.content+b" "*65536))

    def test_only_one_decision_survives_race(self):
        draft = proposal()
        key = self.store.submit(draft)

        def decide(state):
            try:
                verdict = Decision(key, draft.design.proposal_id, state+"-reviewer", state, state+" by owner")
                return self.store.decide(key, verdict)
            except DraftConflict:
                return None

        with ThreadPoolExecutor(2) as pool:
            outcomes = list(pool.map(decide, ("accepted", "rejected")))
        winner, = [v for v in outcomes if v is not None]
        self.restart()
        self.assertEqual(self.store.get(key), winner)
        self.assertEqual(list(self.store.ids()), [key])

    def test_selected_reference_never_follows_a_new_homonym(self):
        def by_name():
            response = subprocess.run([sys.executable, "-B", test_flow.HERE/"recall.py", "--data", self.t.data,
                                       "context"], input=b'{"subjects":[{"type":"decision","title":"Shared"}]}',
                                      capture_output=True, check=True, timeout=10)
            return json.loads(response.stdout)["results"][0]

        def transition(subject, revision, state):
            self.t.key = subject
            self.assertEqual(self.t.review(self.t.review_key, revision, state), 200)

        # The find reader orders by UUID. Make the later arrival fall outside page one.
        x, y = sorted(self.t.cli("propose", "--title", "Shared", "--body", "Local fixture",
                                 "--source", source)["id"] for source in ("minimal", "extended"))
        transition(x, 1, "confirmed")
        chosen = Citation.from_item(by_name()["item"])
        self.assertEqual(chosen.id, x)
        key = self.store.submit(proposal(), citation=chosen)
        saved = self.store.get(key)
        self.assertIs(saved.citation_visible, True)
        verdict = Decision(key, saved.proposal.design.proposal_id, "owner", "accepted", "Original choice")
        self.store.decide(key, verdict)
        transition(y, 1, "confirmed")
        short = subprocess.run([sys.executable, "-B", test_flow.HERE/"recall.py", "--data", self.t.data,
                                "find", "--stdin"], input=b'{"types":["decision"],"limit":1}',
                               capture_output=True, check=True, timeout=10)
        page = json.loads(short.stdout)
        self.assertTrue(page["more"])
        self.assertEqual(page["items"][0]["id"], x)
        self.assertEqual(by_name()["status"], "ambiguous")
        transition(x, 2, "withdrawn")
        self.restart()
        current = Citation.from_item(by_name()["item"])
        self.assertEqual(current.id, y)
        prior = self.store.get(key)
        self.assertEqual(prior.citation, chosen)
        self.assertIs(prior.citation_visible, False)
        self.assertEqual(prior.verdict, verdict)
        other = self.store.submit(proposal(), citation=current)
        self.assertNotEqual(other, key)
        self.assertEqual(self.store.get(other).status, "pending")
        loose = Review(prior.proposal.design.proposal_id, "owner", "accepted")
        for wrong in (prior.verdict, loose):
            with self.assertRaises(ValueError):
                self.store.decide(other, wrong)
        pending = self.store.get(other)
        self.assertEqual(pending.proposal, prior.proposal)
        historical = self.compare(prior)
        observed = historical.observed.mainline
        fresh = pending.compare_main(self.root, mainline=observed)
        self.assertEqual(historical.observed, fresh.observed)
        self.assertEqual((historical.id, historical.citation, historical.citation_visible,
                          historical.status, historical.verdict), (key, chosen, False, "accepted", verdict))
        self.assertEqual((fresh.id, fresh.citation, fresh.citation_visible, fresh.status, fresh.verdict),
                         (other, current, True, "pending", None))
        self.assertFalse(hasattr(verdict, "for_design"))
        for item in (prior, historical, pending, fresh):
            self.assertFalse(hasattr(item, "review"))
            with self.assertRaises(TypeError):
                item.compare_main(self.root, mainline=observed, review=loose)
        for item in (pending, fresh):
            for change in (dict(verdict=verdict), dict(id=prior.id), dict(citation=chosen)):
                with self.assertRaises(ValueError):
                    replace(item, **change)


class Responses(unittest.TestCase):
    def test_bad_material_even_with_a_recomputed_envelope(self):
        store = Drafts(".", "test")
        body = _envelope(proposal(), None)
        for change in (dict(profile='{"schema":2}'), dict(document='{"paths":{}}'),
                       dict(document=body["document"]+" "), dict(project="other"), dict(proposal_id="b"*64)):
            raw = body | change
            result = dict(draft=raw, citation_visible=None, verdict=None, checksum=_fingerprint(None))
            with patch.object(store, "_request", return_value=result), self.assertRaises(ValueError):
                store.get(_fingerprint(["draft/1", raw]))

    def test_invalid_or_unrelated_review(self):
        store = Drafts(".", "test")
        raw = _envelope(proposal(), None)
        key = _fingerprint(["draft/1", raw])
        review = dict(draft_id=key, proposal_id=raw["proposal_id"], reviewer="person",
                      reason="declined", decision="rejected")
        for change in (dict(reason=""), dict(decision="pending"), dict(proposal_id="d"*64), dict(draft_id="e"*64)):
            verdict = review | change
            result = dict(draft=raw, citation_visible=None, verdict=verdict, checksum=_fingerprint(verdict))
            with patch.object(store, "_request", return_value=result), self.assertRaises(ValueError):
                store.get(key)
