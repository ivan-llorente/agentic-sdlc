"""Contract checks and end-to-end technical reads using a separate producer credential."""
from contextlib import redirect_stderr, redirect_stdout
from hashlib import sha256
from io import BytesIO, StringIO
import json
import os
import secrets
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4

import test_lookup
from recall import unique
from readings_command import snapshot, validate_readings


def scan():
    item = dict(type="inventory", title="Ejemplo de uso interno", source="Extracto interno",
                values={"repo": "acme/web"})
    return dict(version=2, request_id="read-01", producer="indexer", repository="acme/web",
                source_revision="c1", items=[item],
                snapshot=dict(type="inventory", count=1, complete=True, generation=0))


def mark():
    return dict(id=str(uuid4()), generation=1, count=1, producer="indexer", repository="acme/web",
                type="inventory", source_revision="c1", received_at="2026-02-01T10:00:00Z")


class ReadContract(unittest.TestCase):
    def invoke(self, status, result, code, payload=None):
        token = secrets.token_urlsafe(32)
        conn = Mock()
        response = conn.getresponse.return_value
        response.status = status
        if status is None:
            conn.getresponse.side_effect = ConnectionResetError
        response.read.return_value = json.dumps(result).encode()
        raw = json.dumps(scan()).encode() if payload is None else payload
        with patch.dict(os.environ, SDLC_PRODUCER_TOKEN=token), patch("sys.stdin", buffer=BytesIO(raw)), \
                redirect_stderr(StringIO()) as err, redirect_stdout(StringIO()) as out:
            self.assertEqual(snapshot(conn, "lab", unique), code)
        if payload is None:
            conn.request.assert_called_once_with("POST", "/v2/batches", raw, {
                "Authorization": "Bearer " + token, "Content-Type": "application/json"})
        else:
            conn.request.assert_not_called()
        if code:
            self.assertFalse(out.getvalue())
        for part in (token, "interno"):
            self.assertNotIn(part, out.getvalue() + err.getvalue())
        return err.getvalue()

    def test_disconnect_and_unverifiable_results(self):
        receipt = dict(mark(), version=2, request_id="read-01")
        valid = dict(receipt=receipt, replayed=False, project="lab", schema=2)
        self.invoke(200, valid, 0)
        self.assertIn("desconocido", self.invoke(None, None, 1))
        for status, body in [(409, valid), (403, {"error": "interno"}), (400, {}), (503, None),
                             (200, dict(valid, project="other")), (200, dict(valid, replayed=1))]:
            self.assertIn("desconocido", self.invoke(status, body, 1))
        for changed in [dict(generation=0), dict(generation=True), dict(count=True), dict(count=2),
                        dict(version=2.0), dict(received_at="2026"), dict(producer="other"), dict(id="x"),
                        dict(type="route"), dict(repository="other"), dict(request_id="other"),
                        dict(source_revision="c2"), dict(extra="interno")]:
            result = dict(valid, receipt=dict(receipt, **changed))
            self.assertIn("desconocido", self.invoke(200, result, 1))

    def test_invalid_item_returns_a_position_without_echoing_content(self):
        problem = dict(error="batch_rejected", reason="invalid_values", position=1)
        self.assertIn("Elemento 1", self.invoke(400, problem, 2))
        self.invoke(400, dict(problem, position=2), 1)
        self.invoke(400, dict(problem, reason="invalid_derivation"), 1)
        self.invoke(400, dict(problem, reason="empty_batch", position=None), 1)
        self.assertIn("Lectura rechazada", self.invoke(400, dict(problem, reason="invalid_derivation",
                                                                position=None), 2))

    def test_ambiguous_envelopes_do_not_send(self):
        request = scan()
        for meta in [dict(count=True), dict(generation=False), dict(count=0), dict(complete=False), dict(type=None)]:
            payload = dict(request, snapshot=dict(request["snapshot"], **meta))
            self.invoke(None, None, 2, json.dumps(payload).encode())
        for payload in [b"{}", b'{"a":1,"a":2}', b"x" * 65537, b"\xff"]:
            self.invoke(None, None, 2, payload)

    def test_conflicting_readings_do_not_represent_empty_sets(self):
        row = dict(mark(), integrated=None)
        for readings in [None, [row, row], [row, dict(row, id=str(uuid4()))], [dict(row, integrated=True)],
                         [dict(row, count=False)], [dict(row, generation=0)], [dict(row, source_revision="")]]:
            with self.assertRaises(ValueError):
                validate_readings(dict(schema=2, project="lab", readings=readings), "lab")


class ReadService(unittest.TestCase):
    def setUp(self):
        self.fixture = test_lookup.LookupTest()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.setUp()
        self.cli = self.fixture.cli
        self.token = secrets.token_urlsafe(32)
        self.permits = self.fixture.data / "derived.json"

    def authorize(self, *requests):
        grants = []
        for request in requests:
            canonical = json.dumps(request, ensure_ascii=False, sort_keys=True,
                                   allow_nan=False, separators=(",", ":")).encode()
            grants.append(dict(producer=request["producer"], repository=request["repository"],
                               type=request["snapshot"]["type"], token_sha256=sha256(self.token.encode()).hexdigest(),
                               digest=sha256(canonical).hexdigest()))
        self.permits.write_text(json.dumps(dict(project="lab", grants=grants)))
        self.permits.chmod(0o600)

    def submit(self, request, code=0):
        with patch.dict(os.environ, SDLC_PRODUCER_TOKEN=self.token):
            result = self.cli("snapshot", code=code, data=json.dumps(request))
        self.assertNotIn(self.token, result)
        self.assertNotIn("interno", result)
        return result if code else json.loads(result)

    def test_grant_replay_empty_read_and_independent_integration(self):
        request = scan()
        args = ("get", "inventory", "--repo", "acme/web", "--single")
        self.assertEqual(json.loads(self.cli("readings"))["readings"], [])
        self.authorize(request)
        first = self.submit(request)
        self.assertFalse(first["replayed"])
        self.assertEqual(self.submit(request), dict(first, replayed=True))
        reading_id = first["receipt"]["id"]
        self.assertIn("Lectura técnica · " + reading_id, self.cli(*args, "--text"))
        row, = json.loads(self.cli("readings"))["readings"]
        self.assertEqual((row["id"], row["generation"], row["integrated"]), (reading_id, 1, None))
        self.fixture.review("integrations", version=2, repository="acme/web", source_revision="c4",
                            source="Log", generation=0)
        empty = dict(request, request_id="read-02", source_revision="c2", items=[],
                     snapshot=dict(request["snapshot"], generation=1, count=0))
        self.authorize(empty)
        self.assertEqual(self.submit(empty)["receipt"]["count"], 0)
        row, = json.loads(self.cli("readings"))["readings"]
        self.assertEqual((row["source_revision"], row["generation"], row["count"], row["integrated"]),
                         ("c2", 2, 0, "c4"))
        self.assertEqual(json.loads(self.cli(*args))["status"], "not_found")
        stale = dict(request, request_id="other")
        self.authorize(stale)
        self.assertIn("Conflicto", self.submit(stale, 2))

    def test_rejected_second_item_keeps_prior_marker(self):
        request = scan()
        self.authorize(request)
        self.submit(request)
        prior = json.loads(self.cli("readings"))
        invalid = dict(request["items"][0], values={"repo": "other"})
        candidate = dict(request, request_id="read-02", source_revision="c2",
                         items=request["items"] + [invalid],
                         snapshot=dict(request["snapshot"], generation=1, count=2))
        self.authorize(candidate)
        self.assertIn("Elemento 2", self.submit(candidate, 2))
        self.assertEqual(json.loads(self.cli("readings")), prior)

    def test_authorization_and_replay_after_revocation(self):
        request = scan()
        self.authorize(request)
        with patch.dict(os.environ, SDLC_PRODUCER_TOKEN=""):
            message = self.cli("snapshot", data=json.dumps(request), code=2)
        self.assertIn("No se envió", message)
        self.assertIn("autorización", self.submit(dict(request, source_revision="other"), 2))
        self.assertEqual(json.loads(self.cli("readings"))["readings"], [])
        self.submit(request)
        self.authorize(dict(request, request_id="other"))
        self.assertIn("autorización", self.submit(request, 2))
        self.permits.unlink()
        self.assertIn("autorización", self.submit(request, 2))
