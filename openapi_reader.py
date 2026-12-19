"""Pinned Git blobs and the direct operations under OpenAPI paths. No reference resolver."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess

from contract_domain import Document, Operation


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate key")
    return result


def _invalid(_):
    raise ValueError("invalid constant")


def decode(data, maximum):
    if not isinstance(data, bytes) or not 0 < len(data) <= maximum:
        raise ValueError("invalid input size")
    result = json.loads(data.decode("utf-8"), object_pairs_hook=_unique, parse_constant=_invalid)
    if not isinstance(result, dict):
        raise ValueError("expected an object")
    return result


_METHODS = {"get", "put", "post", "delete", "options", "head", "patch", "trace"}


def _responses(values):
    if not isinstance(values, dict):
        return False
    declared = False
    for status, response in values.items():
        if status.startswith("x-"):
            continue
        if not re.fullmatch(r"default|[1-5](?:[0-9]{2}|XX)", status) or not isinstance(response, dict):
            return False
        # A reference is a declaration only. Never fetch its target.
        if "$ref" in response:
            ref = response["$ref"]
            if not isinstance(ref, str) or not ref.strip() or any(c.isspace() for c in ref):
                return False
        else:
            description = response.get("description")
            if not isinstance(description, str) or not description.strip():
                return False
        declared = True
    return declared


def operations(data):
    doc = decode(data, 1024 * 1024)
    if (not re.fullmatch(r"3\.[01]\.[0-9]+", doc["openapi"]) or not isinstance(doc["paths"], dict)
            or not isinstance(doc["info"], dict)
            or not all(isinstance(doc["info"][k], str) and doc["info"][k].strip() for k in ("title", "version"))):
        raise ValueError("unsupported contract")
    result = []
    for path, item in sorted(doc["paths"].items()):
        # An empty path item can conceal operations because of an ACL.
        if (not isinstance(item, dict) or not _METHODS.intersection(item)
                or set(item) - _METHODS - {"summary", "description", "servers", "parameters"}):
            raise ValueError("unsupported or incomplete path item")
        for method in sorted(_METHODS.intersection(item)):
            operation = item[method]
            if (not isinstance(operation, dict) or "$ref" in operation
                    or not _responses(operation.get("responses"))):
                raise ValueError("incomplete operation")
            result.append(Operation(method.upper(), path))
    return tuple(result)


def validate_source(source):
    if (not 1 <= len(source) <= 140 or not source.isprintable() or "\\" in source
            or any(c in ("", ".", "..", ".git") for c in source.split("/"))):
        raise ValueError("invalid path")


class PinnedContracts:
    """The operator provides a trusted local Git repository. Files are untrusted data."""

    def __init__(self, root):
        self.root = Path(root).resolve(strict=True)
        if not (self.root / ".git").exists() or self._git("rev-parse", "--show-prefix").strip():
            raise ValueError("expected repository root")

    def _git(self, *args):
        env = dict(PATH=os.defpath, GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull,
                   GIT_NO_LAZY_FETCH="1", GIT_ALLOW_PROTOCOL="", GIT_OPTIONAL_LOCKS="0")
        return subprocess.run(["git", "--no-pager", "--no-replace-objects", "--literal-pathspecs",
                               "-c", "core.fsmonitor=false", *args], cwd=self.root, env=env, check=True,
                              stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, timeout=8).stdout

    def read(self, source, revision):
        if (not re.fullmatch(r"(?:[a-f0-9]{40}|[a-f0-9]{64})", revision)
                or self._git("cat-file", "-t", revision) != b"commit\n"
                or self._git("rev-parse", "--verify", revision + "^{commit}").strip().decode() != revision):
            raise ValueError("expected exact commit")
        validate_source(source)
        entry = self._git("ls-tree", "-z", "--full-tree", revision, "--", source)
        meta, name = entry.split(b"\t", 1)
        mode, kind, oid = meta.split()
        if mode not in (b"100644", b"100755") or kind != b"blob" or name != source.encode() + b"\0":
            raise ValueError("expected a regular file")
        if not 0 < int(self._git("cat-file", "-s", oid)) <= 1024 * 1024:
            raise ValueError("contract exceeds capacity")
        data = self._git("cat-file", "blob", oid)
        return Document(source, hashlib.sha256(data).hexdigest(), operations(data))
