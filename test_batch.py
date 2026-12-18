"""Client and live Brain, including a lost response after commit."""
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from threading import Thread
import unittest
from urllib.parse import urlsplit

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

    def test_disconnect_after_commit_and_concurrent_retries(self):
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
        payload = json.dumps(request())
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
