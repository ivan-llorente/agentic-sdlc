"""Provider-neutral client. Only the local review UI can change decision status."""
import argparse
import around_command
import find_command
import get_command
import handoff
import batch_command
import readings_command
import references_command
import json
import re
import sys
from http.client import HTTPConnection, HTTPException
from pathlib import Path
from uuid import uuid4
from urllib.parse import urlencode


def unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate key")
    return result


def proposal(args, parser):
    keys = ("kind", "title", "body", "source")
    if args.stdin:
        if any(vars(args)[key] is not None for key in keys):
            parser.error("Use --stdin or proposal fields, never both.")
        try:
            raw = sys.stdin.buffer.read(65537)
            if not 0 < len(raw) <= 65536:
                raise ValueError()
            data = json.loads(raw.decode("utf-8"), object_pairs_hook=unique)
            if not isinstance(data, dict) or set(data) != set(keys):
                raise ValueError()
            if any(not isinstance(value, str) or not value.strip() for value in data.values()):
                raise ValueError()
            if data["kind"] not in ("ADR", "PDR", "MD"):
                raise ValueError()
        except (ValueError, RecursionError):
            parser.error("Expected one UTF-8 JSON proposal with kind, title, body and source (up to 64 KiB).")
    else:
        if any(vars(args)[key] is None for key in ("title", "body", "source")):
            parser.error("Provide --title, --body and --source or use --stdin.")
        data = {key: vars(args)[key] for key in keys}
        data["kind"] = args.kind or "MD"
    data["request_id"] = args.request_id if args.request_id is not None else uuid4().hex
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", data["request_id"]):
        parser.error("Invalid request id")
    return data


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--data", type=Path, required=True, help="Local workspace directory")
    parser.add_argument("--project", help="Require this configured local workspace before sending")
    commands = parser.add_subparsers(dest="action", required=True)
    add = commands.add_parser("propose")
    add.add_argument("--stdin", action="store_true", help="Read one proposal from stdin instead of argv")
    add.add_argument("--request-id", help="Reuse only for the same logical proposal")
    handoff.arguments(commands)
    get_command.arguments(commands)
    around_command.arguments(commands)
    refs = commands.add_parser("references", help="Read outbound references of a technical observation")
    refs.add_argument("id", help="Visible item UUID")
    refs.add_argument("--text", action="store_true", help="Readable summary instead of JSON")
    commands.add_parser("batch", help="Submit JSON proposals on stdin (create, change or request withdrawal). "
                        "Retain the body and request_id for retries.")
    commands.add_parser("readings", help="List visible technical reads and known integrations")
    commands.add_parser("snapshot", help="Submit one authorized, complete technical read on stdin. "
                        "Requires SDLC_PRODUCER_TOKEN.")
    commands.add_parser("context", help="Resolve task subjects from JSON on stdin")
    add.add_argument("--kind", choices=["ADR", "PDR", "MD"])
    for key in ["title", "body", "source"]:
        add.add_argument("--" + key)
    find = commands.add_parser("find", help="Find decisions by text or select visible items with --stdin")
    find.add_argument("query", nargs="?", help="Decision text (v1)")
    find.add_argument("--stdin", action="store_true", help="Read one structured JSON selection (v2)")
    find.add_argument("--text", action="store_true", help="Display selected items in blocks with --stdin")
    catalog = commands.add_parser("catalog", help="Discover definitions and supported primitives")
    catalog.add_argument("--version", type=int)
    catalog.add_argument("--keys", action="store_true", help="List declared keys and scopes")
    commands.add_parser("items", help="List visible items").add_argument("--id")
    commands.add_parser("locations", help="Read reviewed location history").add_argument("--id", required=True)
    for action in ("item", "move", "link"):
        commands.add_parser(action, help="Propose via a single JSON object on stdin")
    args = parser.parse_args()
    if args.action == "resume":
        return handoff.run(args)
    try:
        config = json.loads((args.data / "client.json").read_text(encoding="utf-8"))
        if args.project is not None and args.project != config["project"]:
            parser.error("Unexpected workspace")
        port = int(config["port"])
        if not 0 < port < 65536:
            raise ValueError()
        conn = HTTPConnection("127.0.0.1", port, timeout=5)
        if args.action == "snapshot":
            return readings_command.snapshot(conn, config["project"], unique)
        headers = {"Authorization": "Bearer " + config["token"], "Content-Type": "application/json"}
        if args.action == "find":
            if args.stdin and args.query is not None or not args.stdin and (args.query is None or args.text):
                parser.error("Use find QUERY or find --stdin [--text].")
            if args.stdin:
                return find_command.run(args, conn, headers, config["project"], unique)
        if args.action == "around":
            return around_command.run(args, conn, headers, config["project"], unique)
        if args.action == "references":
            return references_command.run(args, conn, headers, config["project"], unique)
        if args.action == "readings":
            return readings_command.readings(conn, headers, config["project"], unique)
        if args.action == "batch":
            return batch_command.run(conn, headers, config["project"], unique)
        if args.action == "get":
            return get_command.run(args, conn, headers, config["project"], unique)
        url = "/v1/decisions"
        protocol = 1 if args.action in ("find", "propose") else 2
        if args.action in ("catalog", "items", "locations"):
            query = {k: v for k, v in vars(args).items() if k in ("version", "id") and v is not None}
            path = "/v2/" + args.action + ("?" + urlencode(query) if query else "")
            conn.request("GET", path, headers=headers)
        elif args.action in ("item", "move", "link", "context"):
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
            body = proposal(args, parser)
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
        if args.action == "catalog" and args.keys:
            result = get_command.key_catalog(result)
        print(json.dumps(result, indent=2, ensure_ascii=False))
    except (OSError, HTTPException, TypeError, KeyError, ValueError):
        parser.error("Memory unavailable. Check --data and the local server.")


if __name__ == "__main__":
    sys.exit(main())
