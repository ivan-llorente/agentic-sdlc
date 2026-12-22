"""One real Git repository, local client, reviewer API and HTTP service."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from urllib.request import Request, urlopen
from uuid import uuid4

from test_capture import HERE, SERVER, PROFILE


class MoveTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.data = Path(folder.name)
        self.repo = self.data / "repo"
        self.repo.mkdir()
        self.profile = self.data / "profile.json"
        self.profile.write_text(json.dumps(PROFILE))
        process = subprocess.Popen([sys.executable, "-B", SERVER, "--data", self.data,
                                    "--project", "demo", "--port", "0"],
                                   text=True, stdout=subprocess.PIPE)
        self.addCleanup(process.stdout.close)
        self.addCleanup(process.wait, 6)
        self.addCleanup(process.terminate)
        self.url, self.token = process.stdout.readline().strip().split("#")
        props = [dict(id=k, label=k, primitive="string", required=True) for k in ("location", "space")]
        concept = dict(id="document", label="File", description="Source", properties=props)
        relation = dict(id="recorded_with", origin="decision", target="document", label="with",
                        inverse="during", description="Same revision")
        self.review("v2/catalog", request_id="setup", version=1, source="test",
                    concepts=[concept], relations=[relation])
        self.git("init", "-q")
        self.git("commit", "-q", "--allow-empty", "-m", "Start")

    def git(self, *args, day=1):
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        env["GIT_COMMITTER_DATE"] = f"2025-03-{day:02d}T00:00:00Z"
        return subprocess.check_output(["git", "-C", self.repo, "-c", "user.name=Demo",
                                        "-c", "user.email=demo@example.org", "-c", "commit.gpgsign=false",
                                        *args], env=env, timeout=8).decode().strip()

    def commit(self, title, day):
        self.git("add", "-A")
        message = f"Decision: {title}\nReason: Reader\nRevisit: Migration"
        self.git("commit", "-q", "-m", message, day=day)
        return self.git("rev-parse", "HEAD")

    def review(self, route, **payload):
        request = Request(self.url + route, json.dumps(payload).encode() if payload else None,
                          {"Authorization": "Bearer " + self.token, "Content-Type": "application/json"})
        with urlopen(request, timeout=5) as response:
            return json.load(response)

    def verify(self, row, state="confirmed"):
        return self.review("v2/review", version=2, request_id=uuid4().hex,
                           id=row["id"], revision=row["revision"], state=state)

    def send(self, commit, fail=False):
        args = [sys.executable, "-B", HERE / "capture.py", "--git", self.repo,
                "--commit", commit, "--profile", self.profile]
        stamp = json.loads(subprocess.check_output(args, timeout=8))["fingerprint"]
        result = subprocess.run(args + ["--data", self.data, "--submit", stamp],
                                timeout=15, capture_output=True)
        if fail:
            self.assertEqual(result.returncode, 2)
            return
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def capture(self, commit):
        self.send(commit)
        row, = self.review("v1/decisions?state=pending")["items"]
        self.review("v1/review", id=row["id"], revision=1, state="confirmed")
        for item in self.review("v2/pending")["items"]:
            self.verify(item)
        self.send(commit)
        link, = self.review("v2/pending")["items"]
        self.verify(link)

    def read(self, *files, **cut):
        subjects = [dict(type="document", values=dict(space="org/repo", location=f)) for f in files]
        result = subprocess.check_output([sys.executable, "-B", HERE / "recall.py",
                                          "--data", self.data, "context"], timeout=8,
                                         input=json.dumps(dict(subjects=subjects, **cut)).encode())
        return json.loads(result)["results"]

    def test_edit_before_transfer_is_reviewed(self):
        a, b = self.repo / "a.txt", self.repo / "b.txt"
        a.write_text("before")
        self.capture(self.commit("Original", 1))
        a.rename(b)
        self.send(self.commit("Relocate", 8))
        b.write_text("after")
        edit = self.commit("Follow up", 10)
        self.send(edit, fail=True)
        self.assertEqual(self.review("v1/decisions?state=pending")["items"], [])
        self.assertEqual(self.review("v2/pending")["items"], [])
        self.verify(self.review("v2/pending")["moves"][0])
        self.capture(edit)
        self.assertEqual(len(self.read("b.txt")[0]["links"]), 2)

    def test_move_gap_replay_and_copy(self):
        a, b, copy = (self.repo / f for f in ("a.txt", "b.txt", "copy.txt"))
        a.write_text("first")
        first = self.commit("Keep column", 1)
        self.capture(first)
        a.write_text("second")
        edit = self.commit("Version export", 3)
        self.capture(edit)
        original, = self.read(a.name)
        old_id = original["item"]["id"]
        a.rename(b)
        moved = self.commit("Relocate", 8)
        a.write_text("new occupant")
        added = self.commit("Rotate logs", 10)
        self.send(added, fail=True)  # Deliberately skip the move.
        self.assertEqual(self.review("v1/decisions?state=pending")["items"], [])
        receipt = self.send(moved)
        self.assertEqual(receipt, self.send(moved))
        pending, = self.review("v2/pending")["moves"]
        self.assertEqual(pending["subject"]["id"], old_id)
        self.assertEqual([x["status"] for x in self.read(a.name, b.name)], ["unresolved"] * 2)
        self.send(added, fail=True)
        reviewed = self.verify(pending)
        self.capture(added)
        self.assertEqual(receipt, self.send(moved))
        self.send(first, fail=True)
        self.send(edit, fail=True)
        self.assertEqual(self.send(added)["files"][0]["status"], "visible")
        copy.write_bytes(b.read_bytes())
        self.capture(self.commit("Independent copy", 11))
        new, moved_to, copied = self.read(a.name, b.name, copy.name)
        self.assertEqual(len({x["item"]["id"] for x in (new, moved_to, copied)}), 3)
        self.assertEqual(moved_to["item"]["id"], old_id)
        self.assertEqual(moved_to["item"]["location"]["id"], reviewed["id"])
        for obj, titles in [(moved_to, ["Keep column", "Version export"]),
                            (new, ["Rotate logs"]), (copied, ["Independent copy"])]:
            self.assertEqual(sorted(link["other"]["title"] for link in obj["links"]), titles)
        old, missing = self.read(a.name, b.name, valid_at="2025-03-07T01:00:00Z")
        self.assertEqual(old["item"]["id"], old_id)
        self.assertEqual(missing, {"status": "unresolved"})
        self.assertEqual(self.review("v2/pending")["items"], [])
        self.assertEqual(self.review("v2/pending")["moves"], [])
        self.verify(moved_to["links"][0], "withdrawn")
        remaining, = self.read(b.name)
        self.assertEqual(len(remaining["links"]), 1)
        self.verify(reviewed, "withdrawn")
        self.assertEqual(self.read(b.name), [{"status": "unresolved"}])
        self.assertEqual(self.read(a.name)[0]["item"]["id"], new["item"]["id"])
