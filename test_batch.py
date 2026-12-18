"""Client and live Brain, including a lost response after commit."""
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from threading import Thread
import unittest
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

import test_lookup
from batch_command import validate


def request():
    def route(method):
        return dict(type="route", title=method, source="API",
                    values=dict(method=method, pattern="/drafts", repo="acme/web"))
    item = dict(type="inventory", title="Inventory", values=dict(repo="acme/web"), source="Report")
    return dict(request_id="scan-18", version=2, producer="indexer", source_revision="abc",
                repository="acme/web", items=[item, route("GET"), route("POST")])


class BatchClient(unittest.TestCase):
    def setUp(self):
        fixture = test_lookup.LookupTest()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        self.cli = fixture.cli
        self.fixture = fixture

    def retry_after_disconnect(self, payload):
        upstream = urlsplit(self.fixture.url).port
        captured = []

        class DropResponse(BaseHTTPRequestHandler):
            def do_POST(self):
                conn = HTTPConnection("127.0.0.1", upstream, timeout=4)
                try:
                    body = self.rfile.read(int(self.headers["Content-Length"]))
                    conn.request("POST", self.path, body, {"Content-Type": "application/json",
                                                          "Authorization": self.headers["Authorization"]})
                    reply = conn.getresponse()
                    captured.append(json.loads(reply.read()))
                    # Upstream has committed. Close this socket without a status line.
                finally:
                    conn.close()

        config_path = self.fixture.data / "client.json"
        original = config_path.read_text()
        with HTTPServer(("127.0.0.1", 0), DropResponse) as proxy:
            worker = Thread(target=proxy.handle_request, daemon=True)
            config_path.write_text(json.dumps(dict(json.loads(original), port=proxy.server_port)))
            worker.start()
            try:
                error = self.cli("batch", data=payload, code=1)
                self.assertIn("Resultado desconocido", error)
            finally:
                config_path.write_text(original)
                worker.join(timeout=6)
        first, = captured
        self.assertFalse(first["replayed"])
        with ThreadPoolExecutor(2) as pool:
            outcomes = list(pool.map(lambda _: json.loads(self.cli("batch", data=payload)), range(2)))
        self.assertEqual(outcomes, [dict(first, replayed=True)] * 2)
        return first

    def test_disconnect_after_commit_and_concurrent_retries(self):
        first = self.retry_after_disconnect(json.dumps(request()))
        self.assertEqual(json.loads(self.cli("items"))["items"], [])
        self.fixture.verify(first["receipt"]["items"][0])
        self.assertEqual(len(json.loads(self.cli("items"))["items"]), 1)
        self.assertIn("Conflicto", self.cli("batch", data=json.dumps(dict(request(), producer="other")), code=2))

    def test_indexed_errors_do_not_echo_input(self):
        data = request()
        data["items"][1]["values"].pop("method")
        message = self.cli("batch", data=json.dumps(data), code=2)
        self.assertIn("Elemento 2 · Clave incompleta. Ninguna propuesta registrada.", message)
        data["items"][1]["title"] = "private@example.org"
        message = self.cli("batch", data=json.dumps(data), code=2)
        self.assertIn("Elemento 2", message)
        self.assertNotIn("private", message)
        self.cli("batch", data='{"request_id":"a","request_id":"b"}', code=2)
        self.cli("batch", data=json.dumps(dict(request(), approved=True)), code=2)
        self.assertFalse(json.loads(self.cli("batch", data=json.dumps(request())))["replayed"])

    def test_malformed_receipt(self):
        sent = request()
        result = json.loads(self.cli("batch", data=json.dumps(sent)))
        receipt = result["receipt"]
        for change in (dict(request_id="another"), dict(version=3), dict(items=receipt["items"][:1]),
                       dict(items=receipt["items"][::-1]), dict(received_at="unknown")):
            with self.assertRaises(ValueError):
                validate(dict(result, receipt=dict(receipt, **change)), sent, "lab")

    def test_inconsistent_responses_leave_result_unknown(self):
        from contextlib import redirect_stderr, redirect_stdout
        from io import BytesIO, StringIO
        from unittest.mock import Mock, patch
        from batch_command import run
        from recall import unique

        payload = json.dumps(request())
        valid = json.loads(self.cli("batch", data=payload))
        receipt = valid["receipt"]
        items = receipt["items"]
        problem = dict(error="batch_rejected", position=50, reason="incomplete_key")
        for status, body in (
            (400, {}), (400, problem), (400, dict(problem, position=None)),
            (400, dict(problem, position=True)), (400, dict(problem, position=1, reason="invalid_work")),
            (400, dict(problem, position=2, reason="private")), (409, valid),
            (200, dict(valid, error="batch_rejected")),
            (200, dict(valid, receipt=dict(receipt, approved=True))),
            (200, dict(valid, receipt=dict(receipt, items=[dict(items[0], approved=True), *items[1:]]))),
        ):
            with self.subTest(status=status, body=body):
                conn = Mock()
                conn.getresponse.return_value.status = status
                conn.getresponse.return_value.read.return_value = json.dumps(body).encode()
                with patch("sys.stdin", buffer=BytesIO(payload.encode())), \
                        redirect_stderr(StringIO()) as err, redirect_stdout(StringIO()) as out:
                    self.assertEqual(run(conn, {}, "lab", unique), 1)
                self.assertEqual(out.getvalue(), "")
                self.assertEqual(err.getvalue(), "Resultado desconocido. Repite el mismo envío con idéntico request_id.\n")

    def test_change_and_stale_base(self):
        item = json.loads(self.cli("batch", data=json.dumps(request())))["receipt"]["items"][0]
        self.fixture.verify(item)
        base = dict(id=item["id"], revision=2)
        change = dict(request()["items"][0], base=base, source="New report")
        data = dict(request(), request_id="revision", items=[change])
        result = json.loads(self.cli("batch", data=json.dumps(data)))
        proposed = result["receipt"]["items"][0]
        self.assertNotEqual(proposed["id"], base["id"])
        self.fixture.review("review", id=proposed["id"], revision=1, version=2, base=base, state="confirmed")
        self.assertTrue(json.loads(self.cli("batch", data=json.dumps(data)))["replayed"])
        msg = self.cli("batch", data=json.dumps(dict(data, request_id="outdated")), code=2)
        self.assertIn("Elemento 1 · Revisa la clave", msg)
        self.assertNotIn(item["id"], msg)
        current = json.loads(self.cli("get", "inventory", "--repo", "acme/web", "--single"))["item"]
        self.assertEqual((current["revision"], current["id"], current["source"]), (3, item["id"], "New report"))

    def test_withdrawal_receipt_does_not_decide_or_reactivate(self):
        self.assertTrue(json.loads(self.cli("catalog"))["capabilities"]["withdrawal_review"])
        self.fixture.examples()
        args = ("get", "route", "--key", "method=GET", "--key", "pattern=/drafts", "--repo", "acme/web")
        active = json.loads(self.cli(*args))["item"]
        base = dict(id=active["id"], revision=active["revision"])
        withdrawal = dict(operation="withdraw", type=active["type"], key=active["key"], base=base,
                          reason="Endpoint retired", source="API v4")
        data = dict(request(), items=[withdrawal])
        payload = json.dumps(data)
        first = self.retry_after_disconnect(payload)
        proposal, = first["receipt"]["items"]
        self.assertNotEqual(proposal["id"], active["id"])
        self.assertEqual(json.loads(self.cli(*args))["item"], active)
        with self.assertRaises(ValueError):
            validate(dict(first, receipt=dict(first["receipt"], items=[dict(proposal, id=active["id"])])), data, "lab")

        # Only the separate reviewer fixture can apply the pending proposal.
        pending = Request(self.fixture.url + "v2/pending", headers={"Authorization": "Bearer " + self.fixture.token})
        with urlopen(pending, timeout=5) as response:
            review, = json.load(response)["withdrawals"]
        self.assertEqual(review["id"], proposal["id"])
        self.fixture.review("review", id=proposal["id"], revision=proposal["revision"], version=2,
                            base=base, state="withdrawn", impact=review["impact"])
        self.assertEqual(json.loads(self.cli("batch", data=payload)), dict(first, replayed=True))
        self.assertEqual(json.loads(self.cli(*args))["status"], "not_found")

    def test_withdrawal_mixed_batch_redacts_errors_and_preserves_scope(self):
        self.fixture.single_examples()
        args = ("get", "inventory", "--single", "--repo", "acme/web")
        active = json.loads(self.cli(*args))["item"]
        base = dict(id=active["id"], revision=active["revision"])
        withdrawal = dict(operation="withdraw", type="inventory", single=True, base=base,
                          reason="Retired inventory", source="Change 3")
        route = request()["items"][1]
        for bad in (dict(withdrawal, reason="private@example.org"),
                    dict(withdrawal, base=dict(base, revision=3)),
                    dict(withdrawal, key={}), dict(withdrawal, state="withdrawn")):
            data = dict(request(), items=[route, bad])
            message = self.cli("batch", data=json.dumps(data), code=2)
            self.assertIn("Elemento 2", message)
            self.assertNotIn("private", message)
            self.assertNotIn(active["id"], message)
        other = dict(request(), repository="acme/mobile", items=[withdrawal])
        self.assertIn("Elemento 1", self.cli("batch", data=json.dumps(other), code=2))
        data = dict(request(), items=[route, withdrawal])
        result = json.loads(self.cli("batch", data=json.dumps(data)))
        self.assertFalse(result["replayed"])
        self.assertEqual(len(result["receipt"]["items"]), 2)
        self.assertEqual(json.loads(self.cli(*args))["item"], active)
