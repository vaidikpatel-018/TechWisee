"""Deterministic, read-only normalization and variant review for a local batch."""

import hashlib
import json
import math
import re
from dataclasses import asdict, dataclass
from itertools import islice
from typing import Iterable

from backend.categories.spec_schemas import SpecFieldDef, get_category_schema
from backend.db.gtin import normalize_gtin
from backend.normalization.parsers import (
    clean_gpu_text,
    clean_processor_text,
    normalize_brand,
    normalize_category,
    parse_battery,
    parse_display_resolution,
    parse_ram,
    parse_storage,
)
from backend.normalization.sources import ProductSourceAdapter, RawProductRecord, SourcePolicy


MAX_RECORDS = 10
REPORT_VERSION = "catalogue-dry-run-v1"
CATEGORIES = {"laptops", "smartphones"}
IDENTITY = ("category", "brand", "model", "mpn", "gtin", "region_code")
CONFIG = ("processor", "ram_gb", "storage_gb")


def _digest(value: object) -> str:
    canonical = json.dumps(value, sort_keys=True, ensure_ascii=True, allow_nan=False, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("ascii")).hexdigest()


def _text(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    return " ".join(value.split()) or None


def _missing(value: object) -> bool:
    return value is None or (
        isinstance(value, str) and value.strip().casefold() in {"", "unknown", "not specified", "n/a", "—", "-"}
    )


def _identity_value(key: str, raw: object) -> str | None:
    value = _text(raw)
    if value is None:
        return None
    if key == "brand":
        return normalize_brand(value)["value"]
    if key == "category":
        return normalize_category(value)["value"]
    if key == "gtin":
        try:
            return normalize_gtin(value)["gtin_14"]
        except ValueError:
            return None
    if key == "region_code":
        return value.upper() if re.fullmatch(r"[A-Za-z]{2}", value) else None
    if key == "mpn":
        return value.upper() if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9./#_-]{1,79}", value) else None
    return value


def _number(raw: object, field: SpecFieldDef) -> int | float | None:
    if type(raw) in (int, float):
        value = raw
    elif isinstance(raw, str):
        text = raw.strip()
        if field.key in {"ram_gb", "storage_gb"} and re.fullmatch(r"\d+(?:\.\d+)?\s*(?:GB|TB|MB)", text, re.I):
            parser = parse_ram if field.key == "ram_gb" else parse_storage
            value = parser(text)["capacity_gb"]
        elif field.key in {"battery_wh", "battery_mah"}:
            value = parse_battery(text)[field.key]
        else:
            unit = re.escape(field.unit) if field.unit else ""
            match = re.fullmatch(rf"(\d+(?:\.\d+)?)(?:\s*{unit})?", text, re.I)
            value = float(match.group(1)) if match else None
    else:
        return None
    if value is None or (value == 0 and not field.allow_zero):
        return None
    if field.min_val is not None and value < field.min_val:
        return None
    if field.max_val is not None and value > field.max_val:
        return None
    if not math.isfinite(value):
        return None
    if field.data_type == "int":
        return int(value) if value % 1 == 0 else None
    return float(value)


def _spec_value(field: SpecFieldDef, raw: object) -> object:
    if field.data_type == "bool":
        return raw if type(raw) is bool else None
    if field.data_type != "str":
        return _number(raw, field)
    value = _text(raw)
    if value is None:
        return None
    if field.key in ("processor", "gpu"):
        parser = clean_processor_text if field.key == "processor" else clean_gpu_text
        return parser(value)["value"]
    if field.key == "resolution_label":
        if not re.fullmatch(r"\d{3,4}\s*[xX×*]\s*\d{3,4}", value):
            return None
        resolution = parse_display_resolution(value)
        return resolution["resolution_label"]
    return value


@dataclass
class _Row:
    policy: SourcePolicy
    record: RawProductRecord
    key: str
    values: dict
    states: dict
    locators: dict
    issues: list[dict]

    def proof(self, field: str) -> bool:
        item = self.record.evidence.get(self.locators.get(field, field))
        return (
            self.policy.kind in {"oem", "authorized_feed"}
            and item is not None
            and item.verified_at is not None
            and item.scope == "exact_variant"
        )

    def exact(self) -> bool:
        if not all(self.values.get(field) and self.proof(field) for field in ("category", "brand", "region_code", *CONFIG)):
            return False
        return any(self.values.get(field) and self.proof(field) for field in ("mpn", "gtin"))


def _key(policy: SourcePolicy, record: RawProductRecord) -> str:
    # A new retrieval timestamp alone does not change the evidence or require an update.
    source = {**asdict(policy), "allowed_operations": sorted(policy.allowed_operations)}
    return _digest({
        "version": REPORT_VERSION,
        "source": source,
        "record": record.external_record_key,
        "revision": record.revision,
        "url": record.source_url,
        "fields": dict(record.fields),
        "evidence": {key: asdict(value) for key, value in record.evidence.items()},
    })


def _normalize(policy: SourcePolicy, record: RawProductRecord, key: str) -> _Row:
    values, states, locators, issues = {}, {}, {}, []
    fields = record.fields
    for name in IDENTITY:
        raw = fields.get(name)
        value = _identity_value(name, raw) if not _missing(raw) else None
        if name == "category" and value not in CATEGORIES:
            value = None
        values[name] = value
        states[name] = "present" if value is not None else ("missing" if _missing(raw) else "invalid")

    if values["category"]:
        schema = get_category_schema(values["category"])
        resolution = _spec_value(schema.field_map()["resolution_label"], fields.get("resolution_label"))
        dimensions = resolution.split("x") if resolution else None
        for field in schema.objective_fields:
            name = field.key
            raw = fields.get(name)
            if name in {"resolution_width_px", "resolution_height_px"} and dimensions:
                index = 0 if name == "resolution_width_px" else 1
                if _missing(raw):
                    raw = int(dimensions[index])
                    locators[name] = "resolution_label"
                elif _spec_value(field, raw) != int(dimensions[index]):
                    issues.append({"field": name, "code": "resolution_dimensions_disagree"})
            value = _spec_value(field, raw) if not _missing(raw) else None
            state = schema.classify_value(name, value, parse_failed=value is None and not _missing(raw))
            values[name] = value if state == "present" else None
            states[name] = state
        states.update({name: "not_applicable" for name in schema.not_applicable_fields})
    issues.extend({"field": name, "code": "invalid_value"} for name, state in states.items() if state == "invalid")
    return _Row(policy, record, key, values, states, locators, issues)


def _anchors(row: _Row) -> set[tuple]:
    values = row.values
    anchors = {("record", row.policy.source_id, row.record.external_record_key)}
    category, brand, market = (values.get(field) for field in ("category", "brand", "region_code"))
    if values.get("gtin"):
        anchors.add(("gtin", values["gtin"]))
    if category and brand and market and values.get("mpn"):
        anchors.add(("mpn", category, brand.casefold(), market, values["mpn"]))
    return anchors


def _groups(rows: list[_Row]) -> list[list[_Row]]:
    groups: list[tuple[set[tuple], list[_Row]]] = []
    for row in rows:
        anchors, group = _anchors(row), [row]
        remaining = []
        for keys, members in groups:
            if anchors & keys:
                anchors.update(keys)
                group.extend(members)
            else:
                remaining.append((keys, members))
        groups = remaining + [(anchors, group)]
    return [members for _, members in groups]


def _priority(row: _Row, name: str) -> tuple:
    return (
        not row.proof(name), not row.policy.upstream_reviewed,
        "publish" not in row.policy.allowed_operations, row.policy.source_id, row.key,
    )


def _field_provenance(row: _Row, name: str, selected: bool) -> dict:
    input_field = row.locators.get(name, name)
    evidence = row.record.evidence.get(input_field)
    return {
        "source_id": row.policy.source_id,
        "external_record_key": row.record.external_record_key,
        "revision": row.record.revision,
        "retrieved_at": row.record.retrieved_at,
        "source_url": evidence.source_url if evidence else row.record.source_url,
        "source_locator": evidence.locator if evidence else f"fields.{input_field}",
        "field_state": row.states[name],
        "raw_value": row.record.fields.get(input_field),
        "normalized_value": row.values.get(name),
        "scope": evidence.scope if evidence else None,
        "verified_at": evidence.verified_at if evidence else None,
        "exact_variant_evidence": row.proof(name),
        "selected": selected,
        "licence": row.policy.licence,
        "attribution": row.policy.attribution,
    }


def _group_report(rows: list[_Row], publication_licence: str | None) -> dict:
    keys = sorted({key for row in rows for key in row.states})
    values, states, provenance, winners = {}, {}, {}, {}
    conflicts = []
    for key in keys:
        observations = sorted((row for row in rows if key in row.states), key=lambda row: _priority(row, key))
        present = [row for row in observations if row.states[key] == "present"]
        # Provider names can differ in case, but a retail model code or configuration must agree.
        distinct = {
            value.casefold() if isinstance(value := row.values[key], str) else value
            for row in present
        }
        if len(distinct) > 1:
            conflicts.append({"field": key, "code": "conflicting_observations"})
        elif present:
            winners[key] = present[0]
        winner = winners.get(key)
        values[key] = winner.values[key] if winner else None
        observed_states = {row.states[key] for row in observations}
        states[key] = (
            "invalid" if len(distinct) > 1 or (not winner and "invalid" in observed_states)
            else "present" if winner
            else "not_applicable" if observed_states == {"not_applicable"}
            else "missing"
        )
        provenance[key] = [
            _field_provenance(row, key, row is winner)
            for row in observations
            if row.locators.get(key, key) in row.record.fields
        ]

    conflicts.extend(issue for row in rows for issue in row.issues if issue["code"] != "invalid_value")
    conflicts = [dict(zip(("field", "code"), item)) for item in sorted({(i["field"], i["code"]) for i in conflicts})]
    if conflicts:
        identity_status = "conflicting"
    elif any(row.exact() for row in rows):
        identity_status = "verified_exact_variant"
    elif (values["gtin"] or values["mpn"]) and all(values.get(key) is not None for key in ("category", "brand", *CONFIG)):
        identity_status = "provisional_spec_match"
    else:
        identity_status = "ambiguous"

    blockers = []
    if identity_status != "verified_exact_variant":
        blockers.append({"code": "identity_not_verified", "field": "identity"})
    category = values["category"]
    required = ("category", "brand", "model", "region_code")
    if category:
        required += tuple(get_category_schema(category).required_keys())
    for key in required:
        if states.get(key) != "present":
            blockers.append({"code": "required_field_not_present", "field": key})
    for key in sorted(winners):
        if not winners[key].proof(key):
            blockers.append({"code": "exact_field_evidence_required", "field": key})
        policy = winners[key].policy
        if "publish" not in policy.allowed_operations or not policy.upstream_reviewed:
            blockers.append({"code": "publication_rights_not_cleared", "field": key})
        licence_token = re.sub(r"[^A-Z0-9]", "", policy.licence.upper())
        share_alike = "BYSA40" in licence_token or "ATTRIBUTIONSHAREALIKE40" in licence_token
        if share_alike and publication_licence != "CC-BY-SA-4.0":
            blockers.append({"code": "share_alike_output_licence_required", "field": key})

    anchors = sorted({key for row in rows for key in _anchors(row) if key[0] != "record"})
    issue_set = sorted({(issue["field"], issue["code"]) for row in rows for issue in row.issues})
    return {
        "candidate_key": _digest(anchors or sorted(_anchors(rows[0]))),
        "identity": {key: values[key] for key in IDENTITY},
        "identity_status": identity_status,
        "objective_specs": {key: value for key, value in values.items() if key not in IDENTITY},
        "spec_field_states": {key: state for key, state in states.items() if key not in IDENTITY},
        "identity_field_states": {key: states[key] for key in IDENTITY},
        "price": None,
        "price_field_state": "missing",
        "rating": None,
        "review_count": None,
        "evaluations": None,
        "field_provenance": provenance,
        "record_keys": sorted(row.key for row in rows),
        "unmapped_fields": sorted({field for row in rows for field in row.record.fields if field not in row.states}),
        "additional_records_in_group": len(rows) - 1,
        "issues": [{"field": key, "code": code} for key, code in issue_set],
        "quarantine": conflicts,
        "publication": {"eligible": not blockers, "blockers": blockers, "output_licence": publication_licence},
    }


def dry_run(adapters: Iterable[ProductSourceAdapter], *, publication_licence: str | None = None) -> dict:
    """Review up to ten records without opening a network or database connection."""
    rows, duplicates, denied, source_ids, fingerprints = [], [], [], set(), set()
    count = 0
    for adapter in adapters:
        policy = adapter.policy
        if policy.source_id in source_ids:
            raise ValueError("Supply one adapter per source ID")
        source_ids.add(policy.source_id)
        if not {"inspect", "normalize"} <= policy.allowed_operations:
            denied.append({"source_id": policy.source_id, "code": "normalization_not_permitted"})
            continue
        batch = list(islice(adapter.records(), MAX_RECORDS - count + 1))
        count += len(batch)
        if count > MAX_RECORDS:
            raise ValueError(f"Dry run supports at most {MAX_RECORDS} records")
        checked = sorted(
            ((_key(policy, record), record) for record in batch),
            key=lambda item: (item[0], item[1].retrieved_at),
        )
        for key, record in checked:
            if key in fingerprints:
                duplicates.append(key)
                continue
            fingerprints.add(key)
            rows.append(_normalize(policy, record, key))

    candidates = sorted(
        (_group_report(group, publication_licence) for group in _groups(sorted(rows, key=lambda row: row.key))),
        key=lambda candidate: candidate["candidate_key"],
    )
    return {
        "mode": "dry_run",
        "version": REPORT_VERSION,
        "records_inspected": count,
        "run_key": _digest([REPORT_VERSION, publication_licence, sorted(fingerprints), sorted(duplicates), sorted(item["source_id"] for item in denied)]),
        "duplicate_record_keys": sorted(duplicates),
        "denied_sources": sorted(denied, key=lambda item: item["source_id"]),
        "candidates": candidates,
    }
