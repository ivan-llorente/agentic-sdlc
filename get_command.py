"""Terminal and HTTP adapters. Only named, explicitly selected components are transmitted."""
import json
import sys
from http.client import HTTPException

from lookup import lookup


def arguments(commands):
    get = commands.add_parser("get", help="Read one item by declared key. See catalog --keys.")
    get.add_argument("type", help="Type identifier from the catalog")
    get.add_argument("--repo", help="Repository identifier for a repository-scoped type")
    keys = get.add_mutually_exclusive_group(required=True)
    keys.add_argument("--single", action="store_true", help="One item per scope, no key fields")
    keys.add_argument("--key", action="append", metavar="FIELD=TEXT", help="Repeat for each string component")
    keys.add_argument("--stdin", action="store_true", help="Read one typed JSON key object from stdin")
    get.add_argument("--text", action="store_true", help="Readable summary instead of JSON")


class LocalReader:
    def __init__(self, connection, headers, unique):
        self.unique = unique
        self.connection = connection
        self.headers = headers

    def get(self, kind, parts, repository):
        payload = dict(type=kind, key=parts) if parts else dict(type=kind, single=True)
        if repository is not None:
            payload["repository"] = repository
        body = json.dumps(payload, allow_nan=False, ensure_ascii=False).encode()
        if len(body) > 65536:
            raise ValueError("request too large")
        self.connection.request("POST", "/v2/get", body, self.headers)
        response = self.connection.getresponse()
        if response.status >= 500:
            raise OSError("service unavailable")
        if response.status != 200:
            raise ValueError("check workspace, permissions, scope and catalog")
        return json.loads(response.read(), object_pairs_hook=self.unique)


def summary(item):
    if item is None:
        return "Sin ficha visible para esa clave y ámbito."
    repo = item["repository"] or "organización"
    lines = [f'{item["title"]} · {item["type"]} · rev. {item["revision"]}', f'Ámbito · {repo}']
    if isinstance(item.get("reading"), str):
        lines.append("Lectura técnica · " + item["reading"])
    if item.get("cardinality") == "one":
        scope = "repositorio" if item["repository"] else "organización"
        lines.append(f"Una ficha por {scope} · Origen declarado · " + item.get("origin", "sin declarar"))
    lines.extend(f"{k} = {json.dumps(v, ensure_ascii=False)}" for k, v in item["values"].items())
    lines.append("Fuente · " + item["source"])
    # Display untrusted labels and sources without terminal control sequences.
    return "\n".join("".join(c if c.isprintable() else repr(c)[1:-1] for c in line) for line in lines)


def run(args, conn, headers, project, unique):
    try:
        if args.single:
            fields = {}
        elif args.stdin:
            raw = sys.stdin.buffer.read(65537)
            if len(raw) > 65536:
                raise ValueError("input too large")
            fields = json.loads(raw.decode("utf-8"), object_pairs_hook=unique)
        else:
            fields = unique([value.split("=", 1) for value in args.key])
        if not isinstance(fields, dict) or (not fields and not args.single):
            raise ValueError("key")
        result = lookup(LocalReader(conn, headers, unique), project, args.type, fields, args.repo)
        print(summary(result["item"]) if args.text else json.dumps(result, ensure_ascii=False, indent=2))
    except (OSError, HTTPException):
        print(json.dumps({"status": "unavailable", "reason": "No response from the local service"}), file=sys.stderr)
        return 1
    except (ValueError, KeyError, TypeError, RecursionError):
        print(json.dumps({"status": "error", "reason": "Check access, scope and catalog --keys. "
                          "Use --single only for one item per scope, --repo ID for repository types, "
                          "and --stdin for typed JSON keys."}), file=sys.stderr)
        return 2
    return 0


def key_catalog(result):
    if not result.get("capabilities", {}).get("declared_keys"):
        raise ValueError("unsupported catalog")
    definitions = []
    for kind in result["concepts"]:
        if "identity" in kind:
            spec = kind["identity"]
            primitives = {p["id"]: p["primitive"] for p in kind["properties"]}
            row = dict(type=kind["id"], label=kind["label"], scope=spec["scope"],
                       fields={k: primitives[k] for k in spec["fields"]},
                       cardinality=spec.get("cardinality", "many"))
            if "origin" in kind:
                row["origin"] = kind["origin"]
            definitions.append(row)
    return dict(project=result["project"], schema=result["schema"], version=result["version"], keys=definitions)
