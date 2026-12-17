"""Optional adapter. A commit provides provenance, not proof of a dependency."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys

from recall import unique

CLI = Path(__file__).with_name("recall.py")


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def read(stream):
    raw = stream.read(65537)
    if len(raw) > 65536:
        raise ValueError()
    return json.loads(raw.decode("utf-8"), object_pairs_hook=unique)


def local_commit(folder, repository, revision):
    folder = Path(folder).resolve()
    # Agent processes can inherit a different repository through GIT_DIR, hooks or worktrees.
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    def git(*args):
        return subprocess.check_output(
            ["git", "--no-replace-objects", "-C", folder, *args],
            stderr=subprocess.DEVNULL, timeout=10, env=env)

    if not re.fullmatch(r"[a-f0-9]{40}|[a-f0-9]{64}", revision):
        raise ValueError()
    root = Path(os.fsdecode(git("rev-parse", "--show-toplevel").removesuffix(b"\n")))
    if root.resolve() != folder:
        raise ValueError()
    # Exclude merges and roots. Never read uncommitted changes or file contents.
    parents = git("rev-list", "--parents", "-1", revision).split()
    if len(parents) != 2 or parents[0].decode() != revision:
        raise ValueError()
    status = git("diff-tree", "--no-ext-diff", "--no-renames", "-r", "--name-status",
                 "-z", parents[1].decode(), revision).decode().split("\x00")[:-1]
    changes = [dict(path=p, status={"M": "modified", "A": "added"}.get(s, "other"))
               for s, p in zip(status[::2], status[1::2])]
    return dict(repository=repository, commit=revision,
                message=git("show", "-s", "--format=%B", revision).decode(), changes=changes)


def plan(profile, event):
    fields = {"repository", "project", "version", "concept", "repo_field", "path_field", "relation"}
    if set(profile) != fields or set(event) != {"repository", "commit", "message", "changes"}:
        raise ValueError()
    repo = profile["repository"]
    if (event["repository"] != repo or not re.fullmatch(r"[A-Za-z0-9_./-]{1,100}", repo)
            or not re.fullmatch(r"[a-f0-9]{40}|[a-f0-9]{64}", event["commit"])
            or type(profile["version"]) is not int or profile["version"] < 1
            or not isinstance(profile["project"], str) or not profile["project"].strip()
            or profile["repo_field"] == profile["path_field"]):
        raise ValueError()
    for key in fields - {"repository", "project", "version"}:
        if not re.fullmatch(r"[a-z][a-z0-9_-]{0,47}", profile[key]):
            raise ValueError()
    # Only the last, explicitly labelled paragraph is eligible for transmission.
    lines = event["message"].rstrip().split("\n\n")[-1].splitlines()
    if len(lines) != 3:
        raise ValueError()
    values = []
    for line, label in zip(lines, ("Decision: ", "Reason: ", "Revisit: ")):
        if not line.startswith(label) or not line[len(label):].strip():
            raise ValueError()
        values.append(line[len(label):].strip())
    title, reason, revisit = values
    source = repo + "@" + event["commit"]
    decision = dict(kind="MD", title=title, body=reason + "\n" + revisit, source=source)
    if len(title) > 140 or len(decision["body"]) > 6000 or "\0" in title + decision["body"]:
        raise ValueError()
    paths = []
    for change in event["changes"]:
        if set(change) != {"path", "status"} or change["status"] not in ("added", "modified"):
            raise ValueError()
        path = change["path"]
        if (not path.strip() or len(path) > 500 or len(path.split("/")[-1]) > 140
                or any(not part.strip() or part in (".", "..") for part in path.split("/"))
                or any(not c.isprintable() for c in path) or path in paths):
            raise ValueError()
        paths.append(path)
    if not 1 <= len(paths) <= 16:
        raise ValueError()
    exposed = "\n".join([title, reason, revisit, repo, *paths])
    if re.search(r"(?i)([\w.+-]+@[\w.-]+\.[a-z]+|-----BEGIN .*PRIVATE KEY|"
                 r"\b(?:password|token|secret|api[_-]?key)\s*[:=]|\bbearer\s+\S+|"
                 r"gh[pousr]_[A-Za-z0-9]{20,}|(?:^|/)\.env(?:\.|$)|\.(?:pem|p12|key)$)",
                 exposed, re.MULTILINE):
        raise ValueError()
    return dict(profile=profile, decision=decision, paths=sorted(paths))


def submit(data, batch):
    profile, decision = batch["profile"], batch["decision"]
    repo, version = profile["repository"], profile["version"]

    def call(command, payload=None, *options):
        args = [sys.executable, "-B", CLI, "--data", data, "--project", profile["project"], command, *options]
        proc = subprocess.run(args, input=json.dumps(payload).encode() if payload else b"",
                              capture_output=True, timeout=15)
        if proc.returncode:
            raise RuntimeError("Client failed. Check project, access, catalog and receipts before resuming.")
        return json.loads(proc.stdout)

    catalog = call("catalog")
    concept = next(c for c in catalog["concepts"] if c["id"] == profile["concept"])
    fields = {profile["repo_field"], profile["path_field"]}
    strings = {p["id"] for p in concept["properties"] if p["primitive"] == "string"}
    required = {p["id"] for p in concept["properties"] if p["required"]}
    relation = next(r for r in catalog["relations"] if r["id"] == profile["relation"])
    if (version != catalog["version"] or not required <= fields <= strings
            or relation["origin"] != "decision" or relation["target"] != concept["id"]):
        raise ValueError()
    selectors = [dict(type=concept["id"], values={profile["repo_field"]: repo,
                                                 profile["path_field"]: path}) for path in batch["paths"]]

    def context(subjects):
        answer = call("context", dict(subjects=subjects))
        if answer["version"] != version or len(answer["results"]) != len(subjects):
            raise ValueError()
        return answer["results"]

    found = context(selectors)
    if any(row["status"] == "ambiguous" for row in found):
        raise RuntimeError("Ambiguous artifact. Resolve identity before sending proposals.")
    key = digest(["decision", decision["source"]])
    receipt = call("propose", decision, "--stdin", "--request-id", key)
    origin = context([dict(id=receipt["id"])])[0].get("item")
    outcome = dict(decision=receipt["id"], visible=bool(origin), files=[])
    for path, selector, row in zip(batch["paths"], selectors, found):
        item = row.get("item")
        if not item:
            fact = call("item", dict(selector, title=path.split("/")[-1], source=decision["source"],
                                    version=version, request_id=digest(["artifact", selector])))
            outcome["files"].append(dict(path=path, id=fact["id"], status="verify_item"))
            continue
        result = dict(path=path, id=item["id"], status="verify_decision")
        if origin:
            link_id = digest(["link", decision["source"], selector, relation["id"]])
            def endpoint(record):
                return dict(id=record["id"], revision=record["revision"])
            edge = call("link", dict(request_id=link_id, version=version, type=relation["id"],
                                     source=decision["source"], origin=endpoint(origin), target=endpoint(item)))
            visible = any(e["id"] == edge["id"] for e in row["links"])
            result.update(link=edge["id"], status="visible" if visible else "verify_link")
        outcome["files"].append(result)
    return outcome


def main():
    parser = argparse.ArgumentParser(description="Preview one change. Send only after reviewing its fingerprint.")
    parser.add_argument("--profile", required=True, type=Path)
    parser.add_argument("--git", type=Path)
    parser.add_argument("--commit")
    parser.add_argument("--data", type=Path)
    parser.add_argument("--submit", help="Exact SHA-256 from the local preview")
    args = parser.parse_args()
    if (args.git is None) != (args.commit is None) or (args.data is None) != (args.submit is None):
        parser.error("Use --git with --commit and --data with --submit.")
    try:
        with args.profile.open("rb") as stream:
            profile = read(stream)
        event = local_commit(args.git, profile["repository"], args.commit) if args.git else read(sys.stdin.buffer)
        batch = plan(profile, event)
        stamp = digest(batch)
        if args.submit is None:
            result = dict(preview=batch, fingerprint=stamp)
        elif stamp != args.submit:
            parser.error("Preview changed. Nothing sent.")
        else:
            result = submit(args.data, batch)
        print(json.dumps(result, indent=2))
    except RuntimeError as err:
        parser.error(str(err))
    except (KeyError, ValueError, TypeError, AttributeError, OSError, StopIteration, subprocess.SubprocessError):
        parser.error("Check the profile, catalog, single revision, decision fields and paths. Reconcile before retrying.")


if __name__ == "__main__":
    main()
