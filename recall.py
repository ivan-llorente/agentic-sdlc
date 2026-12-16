"""Provider-neutral client. Only the local review UI can change decision status."""
import argparse
import json
from http.client import HTTPConnection, HTTPException
from pathlib import Path
from urllib.parse import urlencode


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--data", type=Path, required=True, help="Local workspace directory")
    commands = parser.add_subparsers(dest="action", required=True)
    add = commands.add_parser("propose")
    add.add_argument("--kind", choices=["ADR", "PDR", "MD"], default="MD")
    for key in ["title", "body", "source"]:
        add.add_argument("--" + key, required=True)
    commands.add_parser("find").add_argument("query")
    args = parser.parse_args()
    try:
        config = json.loads((args.data / "client.json").read_text(encoding="utf-8"))
        port = int(config["port"])
        if not 0 < port < 65536:
            raise ValueError()
        conn = HTTPConnection("127.0.0.1", port, timeout=5)
        headers = {"Authorization": "Bearer " + config["token"], "Content-Type": "application/json"}
        url = "/v1/decisions"
        if args.action == "find":
            conn.request("GET", url + "?" + urlencode({"q": args.query}), headers=headers)
        else:
            body = {k: vars(args)[k] for k in ("title", "kind", "body", "source")}
            conn.request("POST", url, json.dumps(body, ensure_ascii=False).encode(), headers)
        response = conn.getresponse()
        if response.status != 200:
            parser.error(f"Service returned {response.status}. Check the input and restart if needed.")
        result = json.loads(response.read())
        if result["project"] != config["project"] or result["schema"] != 1:
            parser.error("Unexpected workspace or protocol")
        print(json.dumps(result, indent=2, ensure_ascii=False))
    except (OSError, HTTPException, TypeError, KeyError, ValueError):
        parser.error("Memory unavailable. Check --data and the local server.")


if __name__ == "__main__":
    main()
