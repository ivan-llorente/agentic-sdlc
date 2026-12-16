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
        self.start()
        item, = self.cli("find", "referencia")["items"]
        self.assertEqual(item["id"], self.key)
        self.assertEqual(item["source"], "CSV v1 §3")
        self.assertEqual(item["body"], "Importador Norte hasta v2")
        self.assertEqual(self.review(old, 2, "withdrawn"), 401)
        self.assertEqual(self.review(self.review_key, 2, "withdrawn"), 200)
        self.assertEqual(self.cli("find", "referencia")["items"], [])


if __name__ == "__main__":
    unittest.main()
