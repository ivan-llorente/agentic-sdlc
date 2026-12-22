"""Local cross-check of trusted artifacts. No Git, service calls, writes or credentials."""
import re

from contract_coverage_domain import (Claim, ContractUse, Coverage, IntegrationTarget, Scope,
                                      compare_inventory, decide_use, reconcile)
from contract_domain import Document, Inventory, Operation
from contract_producer import Prepared, TRANSLATOR, _digest, _item, parse_practice
from find_command import exact, validate
from openapi_reader import _unique, decode, validate_source
from readings_command import check_result, counter, envelope, text, validate_receipt
from sync_domain import Mark, Reading, commit_id


def _operation(item, practice):
    fields = item["values"]
    return Operation(fields[practice.method_field], fields[practice.path_field])


def _inventory(practice, report, items):
    documents = []
    offset = 0
    if not isinstance(report["documents"], list):
        raise ValueError()
    for source, row in zip(practice.sources, report["documents"], strict=True):
        validate_source(source)
        if (set(row) != {"source", "sha256", "count"} or row["source"] != source
                or not re.fullmatch("[a-f0-9]{64}", row["sha256"]) or not counter(row["count"])):
            raise ValueError()
        group = items[offset:offset + row["count"]]
        doc = Document(source, row["sha256"], tuple(_operation(i, practice) for i in group))
        if (len(group) != row["count"] or any(item != _item(practice, doc, op)
                                             for item, op in zip(group, doc.operations))):
            raise ValueError()
        documents.append(doc)
        offset += len(group)
    if offset != len(items) or report["empty_sources"] != [d.source for d in documents if not d.operations]:
        raise ValueError()
    return Inventory(practice, tuple(documents))


def _preparation(scope, profile, prepared):
    if (type(scope) is not Scope or not text(scope.project) or not commit_id(scope.revision)
            or not scope.revision.strip("0") or type(prepared) is not Prepared
            or type(prepared.snapshot) is not bytes):
        raise ValueError()
    config = decode(profile, 65536)
    p = parse_practice(config, scope.repository)
    report = decode(prepared.report, 65536)
    batch = envelope(prepared.snapshot, _unique)
    meta = batch["snapshot"]
    declared = dict(project=scope.project, repository=scope.repository, producer=scope.producer,
                    practice=scope.practice, translator=TRANSLATOR, sources=sorted(p.sources), sends=config["sends"])
    query = dict(types=[scope.kind], repositories=[scope.repository], limit=p.limit)
    if ((p.producer, p.practice, p.kind) != (scope.producer, scope.practice, scope.kind)
            or (batch["producer"], batch["repository"], batch["source_revision"], meta["type"])
            != (scope.producer, scope.repository, scope.revision, scope.kind)
            or not exact(decode(prepared.query, 65536), query)
            or not exact(report, dict(scope=declared, generation=meta["generation"], source_revision=scope.revision,
                                      request_id=batch["request_id"], version=batch["version"],
                                      profile_sha256=_digest(profile), snapshot_sha256=_digest(prepared.snapshot),
                                      count=meta["count"], empty=not batch["items"], empty_sources=report["empty_sources"],
                                      documents=report["documents"]))):
        raise ValueError()
    return _inventory(p, report, batch["items"]), report, batch, query


def _attribution(scope, report, batch, receipt, sync):
    accepted = decode(receipt, 65536)
    validate_receipt(accepted, batch, scope.project)
    row = accepted["receipt"]
    state = decode(sync, 65536)
    check_result(state, scope.project, {"scope", "integration", "reading"})
    reading = Reading(**state["reading"])
    reading.check_report(report)
    if (state["scope"] != dict(repository=scope.repository, producer=scope.producer, type=scope.kind)
            or reading.id != row["id"]):
        raise ValueError()
    integration = Mark(**state["integration"]) if state["integration"] is not None else None
    guard = batch["snapshot"].get("integration_generation")
    # Integration can advance independently after a guarded reading.
    if guard and (not integration or integration.generation < guard
                  or integration.generation == guard and integration.source_revision != scope.revision):
        raise ValueError()
    return row, integration, guard


def _observed(item, p):
    key = item["key"]
    if (set(key) != {p.method_field, p.path_field} or not all(text(value) for value in key.values())
            or item["values"][p.repo_field] != p.repository):
        raise ValueError()
    # Catalog keys are shared. Only this producer promises OpenAPI operations.
    if item["producer"] == p.producer:
        op = _operation(item, p)
        if (item["values"] != {**key, p.repo_field: p.repository}
                or item["title"] != op.title or "location" in item or item["declarations"]):
            raise ValueError()
    return Claim((key[p.method_field], key[p.path_field]), item["source"], item["producer"],
                 item["source_revision"], item["reading"], item["received_at"], item["version"])


def assess(scope: Scope, *, expected: tuple[tuple[str, str], ...] | None, profile: bytes,
           prepared: Prepared, receipt: bytes, sync: bytes, result: bytes) -> Coverage:
    """Compare an independent manifest with prepare() and three authorized JSON responses."""
    return assess_use(scope, expected=expected, profile=profile, prepared=prepared, receipt=receipt,
                      sync=sync, result=result).coverage


def assess_use(scope: Scope, *, expected: tuple[tuple[str, str], ...] | None, profile: bytes,
               prepared: Prepared, receipt: bytes, sync: bytes, result: bytes,
               target: IntegrationTarget | None = None) -> ContractUse:
    """Assess historical coverage and suitability for a separately supplied integration."""
    progress = Coverage()
    try:
        actual, report, batch, query = _preparation(scope, profile, prepared)
        inventory = compare_inventory(expected, actual)
        progress = Coverage(inventory)
        row, integration, guard = _attribution(scope, report, batch, receipt, sync)
        progress = Coverage(inventory, True)
        page = decode(result, 4 * 1024 * 1024)
        validate(page, scope.project, query)
        if page["version"] != row["version"]:
            return ContractUse(progress)
        claims = {Claim((op.method, op.path), _item(actual.practice, doc, op)["source"], scope.producer,
                        scope.revision, row["id"], row["received_at"], row["version"])
                  for doc in actual.documents for op in doc.operations}
        observed = tuple(_observed(item, actual.practice) for item in page["items"])
        coverage = reconcile(inventory, scope.producer, row["id"], claims, observed, page["more"])
        return decide_use(coverage, scope, target, integration, guard)
    except (ValueError, KeyError, TypeError, RecursionError, OverflowError, AttributeError):
        return ContractUse(progress)
