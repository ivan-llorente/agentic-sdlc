"""Integration check. Clone the three repositories as siblings."""
import json
import subprocess
import sys
import tempfile
import unittest
from http.client import HTTPConnection
from pathlib import Path

HERE = Path(__file__).resolve().parent
SERVER = HERE.parent / "agentic-sdlc-brain" / "server.py"


class RoundTrip(unittest.TestCase):
    def start(self):
        self.proc = subprocess.Popen([sys.executable, "-B", SERVER, "--data", self.data,
                                      "--project", "test", "--port", "0"],
                                     stdout=subprocess.PIPE, text=True)
        self.addCleanup(self.stop)
        url = self.proc.stdout.readline().strip()
        self.assertTrue(url.startswith("http://127.0.0.1:"))
        self.review_key = url.split("#")[1]
        self.cfg = json.loads((self.data / "client.json").read_text())

    def stop(self):
        self.proc.terminate()
        self.proc.wait(timeout=5)
        self.proc.stdout.close()

    def cli(self, *args, fail=False):
        result = subprocess.run([sys.executable, "-B", HERE / "recall.py",
                                 "--data", self.data, *args], capture_output=True, timeout=10)
        if fail:
            self.assertNotEqual(result.returncode, 0)
            return
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def review(self, key, revision, state, origin=None):
        conn = HTTPConnection("127.0.0.1", self.cfg["port"], timeout=5)
        headers = {"Authorization": "Bearer " + key, "Content-Type": "application/json"}
        if origin:
            headers["Origin"] = origin
        doc = dict(id=self.key, revision=revision, state=state)
        conn.request("POST", "/v1/review", json.dumps(doc), headers)
        res = conn.getresponse()
        res.read()
        conn.close()
        return res.status

    def test_private_input_and_retry(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.data = Path(tmp.name)
        self.start()
        args = [sys.executable, "-B", HERE / "recall.py", "--data", self.data,
                "propose", "--stdin", "--request-id", "one"]
        data = dict(kind="PDR", title="Cambio", body="Contenido privado", source="Acta v1")
        payload = json.dumps(data)
        for raw, extra in [(payload, ["--kind", "MD"]), (payload, ["--body", "x"]),
                           (payload[:-1] + ', "kind":"ADR"}', []), ("x" * 65537, []),
                           (json.dumps(dict(data, state="confirmed")), []), ("[", [])]:
            bad = subprocess.run(args + extra, input=raw, capture_output=True, text=True, timeout=10)
            self.assertNotEqual(bad.returncode, 0)
            self.assertNotIn(data["body"], bad.stderr + bad.stdout)
        for replayed in (False, True):
            proc = subprocess.run(args, input=payload, capture_output=True, text=True, timeout=10, check=True)
            self.assertNotIn(data["body"], proc.stdout + proc.stderr)
            row = json.loads(proc.stdout)
            self.assertEqual(row.get("replayed", False), replayed)
            self.key = row["id"]
        self.assertFalse(self.cli("find", "Cambio")["items"])
        self.assertEqual(self.review(self.review_key, 1, "confirmed"), 200)
        item, = self.cli("find", "Cambio")["items"]
        self.assertEqual({key: item[key] for key in data}, data)

    def test_receipt_after_lost_response(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.data = Path(tmp.name)
        self.start()
        headers = {"Authorization": "Bearer " + self.cfg["token"], "Content-Type": "application/json"}
        payload = dict(request_id="logical", kind="MD", title="Cambio", body="A", source="Acta v1")
        conn = HTTPConnection("127.0.0.1", self.cfg["port"], timeout=4)
        conn.request("POST", "/v1/decisions", json.dumps(payload), headers)
        # Discard the body and all information about the assigned identity.
        lost = conn.getresponse()
        self.assertEqual(lost.status, 200)
        lost.close()
        conn.close()
        self.stop()
        self.start()
        args = ("propose", "--title", "Cambio", "--source", "Acta v1", "--request-id", "logical")
        replay = self.cli(*args, "--body", "A")
        self.assertTrue(replay["replayed"])
        self.cli(*args, "--body", "B", fail=True)
        other = self.cli("propose", "--title", "Cambio", "--source", "Acta v1", "--body", "B")
        self.assertNotEqual(other["id"], replay["id"])
        conn = HTTPConnection("127.0.0.1", self.cfg["port"], timeout=4)
        self.addCleanup(conn.close)
        conn.request("GET", "/v1/decisions?state=pending",
                     headers={"Authorization": "Bearer " + self.review_key})
        pending = json.loads(conn.getresponse().read())["items"]
        self.assertEqual(sorted(x["id"] for x in pending), sorted([other["id"], replay["id"]]))

    def context(self, *subjects, failed=False):
        result = subprocess.run([sys.executable, "-B", HERE / "recall.py", "--data", self.data, "context"],
                                input=json.dumps({"subjects": subjects}), text=True, capture_output=True, timeout=12)
        if failed:
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(result.stdout, "")
            return
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)["results"]

    def test_new_process_after_restart(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.data = Path(tmp.name)
        self.start()
        self.key = self.cli("propose", "--title", "Conservar referencia",
                            "--body", "Importador Norte hasta v2", "--source", "CSV v1 §3")["id"]
        self.assertEqual(self.cli("find", "referencia")["items"], [])
        self.assertEqual(self.review(self.cfg["token"], 1, "confirmed"), 403)
        self.assertEqual(self.review(self.review_key, 1, "confirmed", "https://example.org"), 403)
        self.assertEqual(self.review(self.review_key, 1, "confirmed"), 200)
        self.assertEqual(self.review(self.review_key, 1, "confirmed"), 409)
        old = self.review_key
        self.stop()
        self.cli("find", "referencia", fail=True)
        self.context({"id": self.key}, failed=True)
        self.start()
        item, = self.cli("find", "referencia")["items"]
        self.assertEqual(item["id"], self.key)
        self.assertEqual(item["source"], "CSV v1 §3")
        self.assertEqual(item["body"], "Importador Norte hasta v2")
        self.assertEqual(self.review(old, 2, "withdrawn"), 401)
        self.assertEqual(self.review(self.review_key, 2, "withdrawn"), 200)
        self.assertEqual(self.cli("find", "referencia")["items"], [])

    def test_hot_catalog_and_bidirectional_lookup(self):
        from uuid import uuid4

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.data = Path(tmp.name)
        self.start()

        def request(path, data, review=True, expected=200):
            conn = HTTPConnection("127.0.0.1", self.cfg["port"], timeout=4)
            self.addCleanup(conn.close)
            token = self.review_key if review else self.cfg["token"]
            conn.request("POST", "/v2/" + path, json.dumps(data),
                         {"Authorization": "Bearer " + token, "Content-Type": "application/json"})
            res = conn.getresponse()
            self.assertEqual(res.status, expected)
            return json.loads(res.read())

        def propose(command, obj):
            proc = subprocess.run([sys.executable, "-B", HERE / "recall.py", "--data", self.data,
                                   command], input=json.dumps(obj), capture_output=True, text=True, timeout=10)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            row = json.loads(proc.stdout)
            self.assertEqual(row["state"], "pending")
            return row["id"]

        def confirm(key):
            return request("review", dict(request_id=uuid4().hex, version=2, id=key,
                                           revision=1, state="confirmed"))

        self.assertEqual(self.cli("catalog")["version"], 1)
        self.key = self.cli("propose", "--title", "Datos", "--body", "Razón", "--source", "Doc v1")["id"]
        self.assertEqual(self.review(self.review_key, 1, "confirmed"), 200)
        kind, prop, rel = ["x" + uuid4().hex for _ in range(3)]
        patch = dict(version=1, request_id="catalog", source="Doc v1", concepts=[
            dict(id=kind, label="Equipo", description="Proyecto", properties=[
                dict(id=prop, label="Área", primitive="string", required=True)])], relations=[
            dict(id=rel, label="afecta", inverse="recibe", description="Impacto",
                 origin="decision", target=kind)])
        request("catalog", patch, False, 403)
        request("catalog", patch)
        self.assertEqual(self.cli("catalog")["concepts"][1]["id"], kind)
        self.assertEqual(self.cli("catalog", "--version", "1")["version"], 1)
        fact = dict(version=2, request_id="fact", type=kind, title="Norte",
                    values={prop:"Área 3"}, source="Doc v2")
        key = propose("item", fact)
        self.assertEqual(propose("item", fact), key)
        self.cli("items", "--id", key, fail=True)
        request("review", dict(version=2, request_id="review", id=key, revision=1,
                               state="confirmed"), False, 403)
        confirm(key)
        link = propose("link", dict(version=2, request_id="link", type=rel, source="Acta v1",
                                     origin=dict(id=self.key, revision=2), target=dict(id=key, revision=2)))
        self.assertEqual(self.cli("items", "--id", key)["links"], [])
        selector = dict(type=kind, values={prop:"Área 3"})
        self.assertEqual(self.context(selector)[0]["status"], "no_visible_links")
        confirm(link)
        self.assertEqual(self.cli("find", "Norte")["items"], [])
        found, unknown = self.context(selector, dict(type=kind, title="Sur"))
        self.assertEqual(found["links"][0]["other"]["id"], self.key)
        self.assertEqual(unknown, {"status": "unresolved"})
        self.context(dict(type=kind, values={prop: False}), failed=True)
        self.assertEqual(self.cli("items", "--id", key)["links"][0]["other"]["body"], "Razón")
        self.assertEqual(self.cli("items", "--id", self.key)["links"][0]["other"]["id"], key)
        previous_key = self.review_key
        self.stop()
        self.start()
        self.assertNotEqual(self.review_key, previous_key)
        conn = HTTPConnection("127.0.0.1", self.cfg["port"], timeout=4)
        self.addCleanup(conn.close)
        conn.request("GET", "/v2/items?id=" + key, headers={"Authorization":"Bearer " + previous_key})
        denied = conn.getresponse()
        self.assertEqual(denied.status, 401)
        self.assertEqual(set(json.loads(denied.read())), {"error"})
        self.assertEqual(self.cli("items", "--id", key)["links"][0]["id"], link)
        self.assertEqual(self.review(self.review_key, 2, "withdrawn"), 200)
        self.assertEqual(self.cli("items", "--id", key)["links"], [])


if __name__ == "__main__":
    unittest.main()
