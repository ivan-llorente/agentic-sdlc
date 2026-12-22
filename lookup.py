"""One exact read for every catalog kind. The server owns identity and visibility."""
from typing import Protocol
from uuid import UUID


class Reader(Protocol):
    def get(self, kind: str, parts: dict, repository: str | None) -> dict: ...


def positive(value):
    return type(value) is int and value > 0


def matches(fields, parts):
    return isinstance(fields, dict) and all(
        k in fields and type(v) in (str, bool, int) and type(fields[k]) is type(v) and fields[k] == v for k, v in parts.items()
    )


def validate_item(item, version, kind, parts, repository):
    scope = "organization" if repository is None else "repository"
    if (not isinstance(item, dict) or item.get("type") != kind or item.get("state") != "confirmed"
            or item.get("cardinality", "many") != ("many" if parts else "one")
            or ("origin" in item and (not isinstance(item["origin"], str) or not item["origin"].strip()))
            or item.get("scope") != scope or "repository" not in item or item["repository"] != repository
            or not positive(item.get("revision")) or not positive(item.get("version")) or item["version"] > version
            or not matches(item.get("key"), parts) or item["key"].keys() != parts.keys()
            or not matches(item.get("values"), parts)):
        raise ValueError("unexpected item")
    for field in ("id", "title", "source", "practice", "owner"):
        if not isinstance(item.get(field), str) or not item[field].strip():
            raise ValueError("missing provenance")
    if "reading" in item and (not isinstance(item["reading"], str)
                              or str(UUID(item["reading"])) != item["reading"]
                              or scope != "repository" or item.get("origin") != "derived"):
        raise ValueError("invalid technical provenance")
    if str(UUID(item["id"])) != item["id"]:
        raise ValueError("invalid identifier")


def lookup(reader: Reader, project: str, kind: str, parts: dict, repository: str | None):
    result = reader.get(kind, parts, repository)
    if (not isinstance(result, dict) or type(result.get("schema")) is not int or result["schema"] != 2
            or result.get("project") != project or not positive(result.get("version")) or "item" not in result):
        raise ValueError("unexpected workspace or protocol")
    item = result["item"]
    if item is not None:
        validate_item(item, result["version"], kind, parts, repository)
    return dict(result, status="found" if item is not None else "not_found")
