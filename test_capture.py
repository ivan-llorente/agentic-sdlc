"""Git adapter contract. Only disposable repositories, data and local credentials."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from urllib.request import Request, urlopen

from capture import digest, local_commit, plan

HERE = Path(__file__).resolve().parent
SERVER = HERE.parent / "agentic-sdlc-brain/server.py"
PROFILE = dict(project="demo", repository="org/repo", concept="document", version=2,
               path_field="location", repo_field="space", relation="recorded_with")
MESSAGE = """Maintenance

Private preamble

Decision: Keep the old format
Reason: Some readers still need it
Revisit: Once the clients are migrated"""
EVENT = dict(repository="org/repo", message=MESSAGE, commit="1" * 40,
             changes=[dict(path="app/main.txt", status="modified"), dict(path="qa/main.txt", status="added")])


class CaptureTest(unittest.TestCase):
    def test_scoped_plan(self):
        batch = plan(PROFILE, EVENT)
        self.assertNotIn("Private preamble", json.dumps(batch))
        self.assertEqual(batch["paths"], ["app/main.txt", "qa/main.txt"])
        self.assertEqual(batch, plan(PROFILE, dict(EVENT, changes=list(reversed(EVENT["changes"])))))
        self.assertNotEqual(digest(batch), digest(plan(PROFILE, dict(EVENT, commit="2" * 40))))

    def test_invalid_or_sensitive_input(self):
        for bad in [dict(repository="org/other"), dict(message="Task"), dict(commit="HEAD"),
                    dict(message=MESSAGE + "\nReason: duplicate"),
                    dict(message=MESSAGE + " token=abc"), dict(message=MESSAGE + " a@b.test"),
                    dict(changes=[]), dict(changes=EVENT["changes"] * 2),
                    dict(changes=[dict(path="old", status="renamed")]),
                    dict(changes=[dict(path=str(i), status="added") for i in range(17)])]:
            with self.assertRaises(ValueError):
                plan(PROFILE, dict(EVENT, **bad))
        for name in ("../a", ".env", "folder/.env.dev", "private.key", "a\nb", "/root", "empty/ "):
            with self.assertRaises(ValueError):
                plan(PROFILE, dict(EVENT, changes=[dict(path=name, status="modified")]))

    def test_git_only_reads_the_selected_revision(self):
        with tempfile.TemporaryDirectory() as repo:
            def git(*args):
                return subprocess.check_output(["git", "-C", repo, "-c", "user.name=Demo",
                                                "-c", "user.email=demo@example.org", *args]).decode().strip()
            git("init", "-q")
            git("commit", "-q", "--allow-empty", "-m", "Start")
            file = Path(repo) / "main.txt"
            file.write_text("not sent")
            git("add", "main.txt")
            git("commit", "-q", "-m", MESSAGE)
            revision = git("rev-parse", "HEAD")
            file.write_text("uncommitted")
            (Path(repo) / "local").write_text("extra")
            child = Path(repo) / "child"
            child.mkdir()
            with patch.dict("os.environ", {"GIT_DIR": str(child), "GIT_WORK_TREE": str(child)}):
                result = local_commit(repo, "org/repo", revision)
                with self.assertRaises(ValueError):
                    local_commit(child, "org/repo", revision)
            self.assertEqual(plan(PROFILE, result)["paths"], ["main.txt"])
            self.assertNotIn("not sent", str(result))
            self.assertNotIn("uncommitted", str(result))

    def test_propose_review_resume_and_withdraw(self):
        with tempfile.TemporaryDirectory() as folder:
            proc = subprocess.Popen([sys.executable, "-B", SERVER, "--data", folder, "--project", "demo",
                                     "--port", "0"], text=True, stdout=subprocess.PIPE)
            try:
                url, token = proc.stdout.readline().strip().split("#")
                def http(route, body=None):
                    req = Request(url + route, json.dumps(body).encode() if body else None,
                                  {"Authorization": "Bearer " + token, "Content-Type": "application/json"})
                    with urlopen(req, timeout=5) as res:
                        return json.load(res)
                profile = Path(folder) / "profile.json"
                def run(settings=PROFILE, stamp=None, fail=False):
                    profile.write_text(json.dumps(settings))
                    command = [sys.executable, "-B", HERE / "capture.py", "--profile", profile]
                    if stamp:
                        command += ["--data", folder, "--submit", stamp]
                    result = subprocess.run(command, input=json.dumps(EVENT), text=True, timeout=20,
                                            capture_output=True)
                    if fail:
                        self.assertNotEqual(result.returncode, 0)
                        return
                    self.assertEqual(result.returncode, 0, result.stderr)
                    return json.loads(result.stdout)
                props = [dict(id=k, label=k, primitive="string", required=True) for k in ("location", "space")]
                concept = dict(id="document", label="File", description="Source", properties=props)
                rel = dict(id="recorded_with", origin="decision", target="document", label="with",
                           inverse="during", description="Same revision only")
                http("v2/catalog", dict(request_id="setup", version=1, source="test", concepts=[concept],
                                        relations=[rel]))
                stamp = run()["fingerprint"]
                run(stamp="incorrect", fail=True)
                for bad in (dict(PROFILE, version=3), dict(PROFILE, project="other"),
                            dict(PROFILE, relation="missing")):
                    run(bad, run(bad)["fingerprint"], fail=True)
                self.assertEqual(http("v1/decisions?state=pending")["items"], [])
                self.assertEqual(http("v2/pending")["items"], [])
                first = run(stamp=stamp)
                self.assertEqual(first, run(stamp=stamp))
                self.assertEqual(http("v2/items")["items"], [])
                row, = http("v1/decisions?state=pending")["items"]
                http("v1/review", dict(id=row["id"], revision=1, state="confirmed"))
                def review(items, state):
                    for i in items:
                        http("v2/review", dict(id=i["id"], request_id=state + i["id"],
                                               version=2, revision=i["revision"], state=state))
                facts = http("v2/pending")["items"]
                self.assertEqual(len(facts), 2)
                review(facts, "confirmed")
                run(stamp=stamp)
                links = http("v2/pending")["items"]
                self.assertEqual(len(links), 2)
                self.assertFalse(http("v2/items?id=" + row["id"])["links"])
                review(links, "confirmed")
                self.assertEqual([x["status"] for x in run(stamp=stamp)["files"]], ["visible"] * 2)
                review(http("v2/items?id=" + row["id"])["links"], "withdrawn")
                self.assertEqual([x["status"] for x in run(stamp=stamp)["files"]], ["verify_link"] * 2)
                self.assertEqual(http("v2/pending")["items"], [])
            finally:
                proc.terminate()
                proc.wait(timeout=5)
                proc.stdout.close()
