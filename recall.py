"""Provider-neutral client. Only the local review UI can change decision status."""
import argparse
import json
import re
import sys
from http.client import HTTPConnection, HTTPException
from pathlib import Path
from uuid import uuid4
from urllib.parse import urlencode


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--data", type=Path, required=True, help="Local workspace directory")
    commands = parser.add_subparsers(dest="action", required=True)
    add = commands.add_parser("propose")
    add.add_argument("--request-id", help="Reuse only for the same logical proposal")
    commands.add_parser("context", help="Resolve task subjects from JSON on stdin")
    add.add_argument("--kind", choices=["ADR", "PDR", "MD"], default="MD")
    for key in ["title", "body", "source"]:
        add.add_argument("--" + key, required=True)
    commands.add_parser("find").add_argument("query")
    catalog = commands.add_parser("catalog", help="Discover definitions and supported primitives")
    catalog.add_argument("--version", type=int)
    commands.add_parser("items", help="List visible items").add_argument("--id")
    for action in ("item", "link"):
        commands.add_parser(action, help="Propose via a single JSON object on stdin")
    args = parser.parse_args()
    try:
        config = json.loads((args.data / "client.json").read_text(encoding="utf-8"))
        port = int(config["port"])
        if not 0 < port < 65536:
            raise ValueError()
        conn = HTTPConnection("127.0.0.1", port, timeout=5)
        headers = {"Authorization": "Bearer " + config["token"], "Content-Type": "application/json"}
        url = "/v1/decisions"
        protocol = 1 if args.action in ("find", "propose") else 2
        if args.action in ("catalog", "items"):
            query = {k: v for k, v in vars(args).items() if k in ("version", "id") and v is not None}
            path = "/v2/" + args.action + ("?" + urlencode(query) if query else "")
            conn.request("GET", path, headers=headers)
        elif args.action in ("item", "link", "context"):
            body = sys.stdin.buffer.read(65537)
            if not 0 < len(body) <= 65536:
                parser.error("Provide one JSON object of at most 64 KiB on stdin.")
            if args.action == "context":
                # Keep the original bytes so the server can reject duplicate keys.
                conn.request("POST", "/v2/context", body, headers)
                first = conn.getresponse()
                if first.status != 200:
                    parser.error(f"HTTP {first.status}. Context unavailable. Check catalog, service and access.")
                preview = json.loads(first.read())
                if preview["project"] != config["project"] or preview["schema"] != protocol:
                    parser.error("Unexpected workspace or protocol")
                headers["X-Context-Snapshot"] = preview["snapshot"]
                conn.request("POST", "/v2/context", body, headers)
            else:
                conn.request("POST", "/v2/" + args.action + "s", body, headers)
        elif args.action == "find":
            conn.request("GET", url + "?" + urlencode({"q": args.query}), headers=headers)
        else:
            body = {k: vars(args)[k] for k in ("title", "kind", "body", "source")}
            body["request_id"] = args.request_id if args.request_id is not None else uuid4().hex
            if not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", body["request_id"]):
                parser.error("Invalid request id")
            print("request_id:", body["request_id"], file=sys.stderr, flush=True)
            conn.request("POST", url, json.dumps(body, ensure_ascii=False).encode(), headers)
        response = conn.getresponse()
        if response.status != 200:
            hints = {400: "Check fields and supported types against the catalog.",
                     401: "Check the current local credentials.", 403: "Operation unavailable for this role.",
                     404: "Record unavailable.", 409: "Reload the catalog and records before retrying."}
            if args.action == "context" and response.status == 409:
                parser.error("Context changed. Discard and repeat the query.")
            if args.action == "propose" and response.status == 409:
                parser.error("Request id conflict. Reconcile with the original proposal before retrying.")
            parser.error(f"HTTP {response.status}. " + hints.get(response.status, "Memory unavailable."))
        result = json.loads(response.read())
        if result["project"] != config["project"] or result["schema"] != protocol:
            parser.error("Unexpected workspace or protocol")
        if args.action == "context" and result["snapshot"] != preview["snapshot"]:
            parser.error("Context changed. Discard and repeat the query.")
        if args.action == "propose":
            result["request_id"] = body["request_id"]
        print(json.dumps(result, indent=2, ensure_ascii=False))
    except (OSError, HTTPException, TypeError, KeyError, ValueError):
        parser.error("Memory unavailable. Check --data and the local server.")


if __name__ == "__main__":
    main()
