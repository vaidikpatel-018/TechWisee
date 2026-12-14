"""Validate a private synthetic collector envelope without staging anything."""

from collections import defaultdict
from dataclasses import dataclass
from hashlib import sha256
import json
import math

from backend.categories.registry import CATEGORIES
from backend.categories.spec_schemas import get_category_schema
from backend.integration.contracts import HEX_DIGEST, fixture_url, read_json, require_fields, text, utc_stamp
from backend.normalization.ingestion import CATEGORIES as REVIEW_CATEGORIES, MAX_RECORDS, _spec_value, dry_run
from backend.normalization.sources import FieldEvidence, RawProductRecord, SourcePolicy


SCOPES = {"family": 0, "configuration": 1, "indian_configuration": 2, "exact_variant": 3}
STATES = {"present", "missing", "invalid", "not_applicable", "conflicting", "unknown", "ambiguous", "multiple_options"}
VERIFICATIONS = {"synthetic_fixture", "unverified", "confirmed", "single_source_supported", "supplementary_observation"}


@dataclass(frozen=True)
class Adapter:
    policy: SourcePolicy
    batch: list

    def records(self):
        return iter(self.batch)


def _safe_value(value, depth=0):
    if depth > 8:
        raise ValueError("Evidence value nesting exceeds the limit")
    if isinstance(value, dict):
        if len(value) > 64:
            raise ValueError("Evidence object is oversized")
        for key, item in value.items():
            text(key)
            _safe_value(item, depth + 1)
    elif isinstance(value, list):
        if len(value) > 80:
            raise ValueError("Evidence array is oversized")
        for item in value:
            _safe_value(item, depth + 1)
    elif isinstance(value, str):
        if len(value) > 4096:
            raise ValueError("Evidence text is oversized")
    elif type(value) in (int, float):
        if not math.isfinite(value):
            raise ValueError("Evidence must be finite")
    elif value is not None and type(value) is not bool:
        raise ValueError("Unknown evidence value")


def _check_field(field, scope, captured):
    require_fields(field, "field raw normalized unit qualifier state verification identity_scope source_id source_url snapshot_sha256 locator permission_scope checked_at")
    name = text(field["field"])
    if (field["state"] not in STATES or field["verification"] not in VERIFICATIONS
            or field["identity_scope"] not in SCOPES or SCOPES[field["identity_scope"]] > SCOPES[scope]
            or field["permission_scope"] != "synthetic_private_review" or utc_stamp(field["checked_at"]) > captured):
        raise ValueError("Unresolved evidence scope, state or timestamp")
    if (not HEX_DIGEST.fullmatch(text(field["snapshot_sha256"])) or
            not text(field["source_id"]).startswith("synthetic:")):
        raise ValueError("Expected a pinned synthetic source")
    fixture_url(field["source_url"])
    text(field["locator"], max_length=512)
    for key in ("unit", "qualifier"):
        if field[key] is not None:
            text(field[key])
    _safe_value(field["raw"])
    _safe_value(field["normalized"])
    if (field["state"] == "present") != (field["normalized"] is not None):
        raise ValueError("Field state and normalized value disagree")
    return name


def _evaluate(name, field, schema):
    if field["state"] != "present":
        return "state_preserved"
    spec = schema.field_map().get(name)
    qualifier = field["qualifier"]
    if (name in {"ram_gb", "storage_gb"} and qualifier != "installed" or
        name in {"ram_expandable_max_gb", "storage_expandable_max_gb"} and qualifier != "maximum_supported" or
        qualifier in {"starting", "conditional", "available_options", "licensed_only"}):
        return "measurement_scope_held"
    if name == "video_label":
        return "camera_modes_preserved_separately"
    if spec is None:
        return "private_sidecar"
    if (spec.unit and field["unit"] != spec.unit) or _spec_value(spec, field["normalized"]) is None:
        return "destination_type_or_unit_held"
    return "private_schema_match"


def review_fixture(path):
    envelope = read_json(path)
    require_fields(envelope, "schema_version payload_sha256 payload")
    if type(envelope["schema_version"]) is not int or envelope["schema_version"] != 1:
        raise ValueError("Unsupported evidence contract version")
    data = envelope["payload"]
    require_fields(data, "evidence_mode producer_revision captured_at records")
    serialized = json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
    if sha256(serialized).hexdigest() != envelope["payload_sha256"] or data["evidence_mode"] != "synthetic":
        raise ValueError("Digest mismatch or unsupported evidence mode")
    revision = text(data["producer_revision"])
    captured_at = data["captured_at"]
    captured = utc_stamp(captured_at)
    if not isinstance(data["records"], list) or not 1 <= len(data["records"]) <= 30:
        raise ValueError("Invalid record count")
    seen, review, adapters = set(), [], defaultdict(list)
    for record in data["records"]:
        require_fields(record, "record_id category brand model identity_scope fields")
        record_id = text(record["record_id"])
        category, brand, model = (text(record[field]) for field in ("category", "brand", "model"))
        scope = record["identity_scope"]
        fields = record["fields"]
        if (not record_id.startswith("fixture-") or record_id in seen or category not in CATEGORIES or scope not in SCOPES
                or not isinstance(fields, list) or not 1 <= len(fields) <= 64):
            raise ValueError("Invalid synthetic identity or field count")
        seen.add(record_id)
        schema = get_category_schema(category, external=True)
        row = {"record_id": record_id, "category": category, "identity_scope": scope,
               "exact_configuration_promoted": False, "fields": {}}
        normalized, evidence = {"category": category, "brand": brand, "model": model}, {}
        for field in fields:
            name = _check_field(field, scope, captured)
            if name in row["fields"]:
                raise ValueError("Repeated field in record")
            decision = _evaluate(name, field, schema)
            row["fields"][name] = {**field, "review_status": decision}
            if decision == "private_schema_match":
                normalized[name] = field["normalized"]
                # Normalization here is a diagnostic observation, with no published exact-variant proof.
                evidence[name] = FieldEvidence(field["source_url"], field["locator"], "family")
        review.append(row)
        if category in REVIEW_CATEGORIES:
            first = fields[0]
            adapters[first["source_id"]].append(RawProductRecord(record_id, revision, captured_at,
                                                                  first["source_url"], normalized, evidence))
    if sum(len(items) for items in adapters.values()) > MAX_RECORDS:
        raise ValueError("Existing normalization dry-run record limit exceeded")
    inputs = [Adapter(SourcePolicy(source, "synthetic fixture", frozenset({"inspect", "normalize"}),
                                   "synthetic fixture", "private fixture review"), records)
              for source, records in adapters.items()]
    existing = dry_run(inputs)
    return {"schema_version": 1, "synthetic": True, "mode": "private_review_only", "can_stage": 0,
            "can_activate": 0, "payload_sha256": envelope["payload_sha256"], "records": review,
            "techwisee_dry_run_records": existing["records_inspected"]}
