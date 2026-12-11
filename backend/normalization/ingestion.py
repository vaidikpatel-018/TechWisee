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
from backend.engine.recommender import assess_specification_recommendation
from backend.normalization.parsers import (
    clean_gpu_text,
    clean_processor_text,
    normalize_brand,
    normalize_category,
    parse_battery,
    parse_display_resolution,
    parse_megapixels,
    parse_ram,
    parse_storage,
    parse_watts_rms,
)
from backend.normalization.sources import (
    GRANULAR_PERMISSION_USES,
    PERMISSION_USES,
    ProductSourceAdapter,
    RawProductRecord,
    SourcePolicy,
)


MAX_RECORDS = 10
KEY_VERSION = "catalogue-dry-run-v1"
REPORT_VERSION = "catalogue-dry-run-v2"
CATEGORIES = {"laptops", "smartphones"}
IDENTITY = ("category", "brand", "model", "mpn", "gtin", "region_code")
CONFIGURATION_LABELS = ("product_family", "manufacturer_model")
CONFIG = ("processor", "ram_gb", "storage_gb")
CONFIG_IDENTITY = ("category", "brand", "model", "region_code", *CONFIG)
CATEGORY_MATERIAL_FIELDS = {"laptops": ("gpu",), "smartphones": ()}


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
        elif field.key == "megapixels":
            value = parse_megapixels(text)["megapixels"]
        elif field.key == "watts_rms":
            value = parse_watts_rms(text)["watts_rms"]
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
    if field.key in {"megapixels", "watts_rms"} and float(value).is_integer():
        return int(value)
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

    def proof(self, field: str, *scopes: str) -> bool:
        item = self.record.evidence.get(self.locators.get(field, field))
        return (
            self.policy.kind in {"oem", "authorized_feed"}
            and item is not None
            and item.verified_at is not None
            and item.scope in (scopes or ("exact_variant",))
        )

    def exact(self) -> bool:
        if not all(self.values.get(field) and self.proof(field) for field in ("category", "brand", "region_code", *CONFIG)):
            return False
        return any(self.values.get(field) and self.proof(field) for field in ("mpn", "gtin"))

    def configuration_proof(self, field: str) -> bool:
        if self.proof(field, "exact_variant", "configuration"):
            return True
        review = self.record.configuration_review
        return bool(review and review.regional_differences_resolved and (
            self.locators.get(field, field) in ("category", "brand", "model", "processor", *CONFIGURATION_LABELS,
                                               *review.material_fields, *review.applicable_fields)
            and self.proof(field, "family")
        ))

    def _has_verified_manufacturer_mpn(self) -> bool:
        return (
            self.policy.kind in {"oem", "authorized_feed"}
            and bool(self.values.get("mpn"))
            and self.proof("mpn", "exact_variant", "configuration")
            and bool(self.values.get("model"))
            and self.proof("model", "exact_variant", "configuration")
        )

    def configuration_fields(self) -> tuple[str, ...]:
        review = self.record.configuration_review
        labels = tuple(name for name in CONFIGURATION_LABELS if self.states.get(name) == "present")
        category_fields = CATEGORY_MATERIAL_FIELDS.get(self.values["category"], ())
        known = tuple(name for name in category_fields if self.states.get(name) == "present" and self.configuration_proof(name))
        reviewed = tuple(sorted(review.material_fields)) if review else ()
        return tuple(dict.fromkeys(CONFIG_IDENTITY + labels + known + reviewed))

    def verified_configuration(self) -> bool:
        review = self.record.configuration_review
        if review and not review.regional_differences_resolved:
            return False
        if self.exact() and self.values["model"] and self.proof("model"):
            return all(self.states.get(field) == "present" and self.configuration_proof(field)
                       for field in self.configuration_fields())
        if self._has_verified_manufacturer_mpn():
            return all(self.states.get(field) == "present" and self.configuration_proof(field)
                       for field in self.configuration_fields())
        return bool(review and all(self.states.get(field) == "present" for field in CONFIGURATION_LABELS) and all(
            self.states.get(field) == "present" and self.configuration_proof(field)
            for field in self.configuration_fields()
        ))

    def configuration_key(self) -> str:
        return _digest({field: value.casefold() if isinstance(value := self.values[field], str) else value
                        for field in self.configuration_fields()})


def _key(policy: SourcePolicy, record: RawProductRecord) -> str:
    # A new retrieval timestamp alone does not change the evidence or require an update.
    source = {**asdict(policy), "allowed_operations": sorted(policy.allowed_operations)}
    if not policy.permissions:
        source.pop("permissions")
    assessments = {name: asdict(value) for name in ("configuration_review", "retail_listing")
                   if (value := getattr(record, name)) is not None}
    return _digest({
        "version": KEY_VERSION,
        "source": source,
        "record": record.external_record_key,
        "revision": record.revision,
        "url": record.source_url,
        "fields": dict(record.fields),
        "evidence": {key: asdict(value) for key, value in record.evidence.items()},
        **assessments,
    })


def _normalize(policy: SourcePolicy, record: RawProductRecord, key: str) -> _Row:
    values, states, locators, issues = {}, {}, {}, []
    fields = record.fields
    for name in IDENTITY + tuple(name for name in CONFIGURATION_LABELS if name in fields):
        raw = fields.get(name)
        value = _identity_value(name, raw) if not _missing(raw) else None
        if name == "category" and value not in CATEGORIES:
            value = None
        values[name] = value
        states[name] = "present" if value is not None else ("missing" if _missing(raw) else "invalid")

    if values["category"]:
        schema = get_category_schema(values["category"], external=True)
        review = record.configuration_review
        if review and not set(review.material_fields + review.applicable_fields) <= schema.field_map().keys():
            raise ValueError("Configuration review must reference objective category fields")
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
                    values[name], states[name] = None, "invalid"
                    continue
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
    if not (values.get("gtin") or values.get("mpn")) and row.verified_configuration():
        anchors.add(("configuration", row.configuration_key()))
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
        not row.configuration_proof(name), not row.policy.permits("public_display"),
        not row.proof(name), not row.policy.upstream_reviewed, row.policy.source_id, row.key,
    )


def _field_provenance(row: _Row, name: str, selected: bool, bound: bool) -> dict:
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
        "configuration_evidence": row.configuration_proof(name),
        "bound_to_configuration": bound,
        "selected": selected,
        "licence": row.policy.licence,
        "attribution": row.policy.attribution,
    }


def _permission_report(policy: SourcePolicy) -> dict:
    has_granular = any(key in policy.permissions for key in GRANULAR_PERMISSION_USES)
    uses = PERMISSION_USES if (not policy.permissions or has_granular) else tuple(
        use for use in PERMISSION_USES if use not in GRANULAR_PERMISSION_USES or use in policy.permissions
    )
    decisions = {}
    for use in uses:
        decision = policy.permissions.get(use)
        if decision:
            decisions[use] = {
                **asdict(decision),
                "source_id": decision.source_id or policy.source_id,
                "field_scope": list(decision.field_scope),
            }
        else:
            status = (
                "allowed"
                if (not policy.permissions and policy.permits(use))
                else "not_assessed"
            )
            decisions[use] = {
                "status": status,
                "evidence_url": None,
                "rationale": "Legacy source policy" if not policy.permissions else "No recorded decision for this use",
                "source_id": policy.source_id,
                "field_scope": [],
                "reviewer": None,
                "reviewed_at": None,
                "expires_at": None,
            }
    return {"licence": policy.licence, "attribution": policy.attribution,
            "policy_reference": policy.policy_reference, "decisions": decisions}


def _share_alike_blocker(policy: SourcePolicy, publication_licence: str | None) -> str | None:
    licence = re.sub(r"[^A-Z0-9]", "", policy.licence.upper())
    if ("BYSA30" in licence or "ATTRIBUTIONSHAREALIKE30" in licence) and publication_licence != "CC-BY-SA-3.0":
        return "share_alike_output_licence_required"
    if ("BYSA40" in licence or "ATTRIBUTIONSHAREALIKE40" in licence) and publication_licence != "CC-BY-SA-4.0":
        return "share_alike_output_licence_required"
    return None


def _display_blocker(
    policy: SourcePolicy,
    publication_licence: str | None,
    *,
    field: str | None = None,
    scope_tags: tuple[str, ...] = (),
) -> str | None:
    if not (
        policy.permits("factual_spec_citation", field=field, scope_tags=scope_tags)
        and policy.permits("first_party_catalog_display", field=field, scope_tags=scope_tags)
    ):
        return "publication_rights_not_cleared"
    return _share_alike_blocker(policy, publication_licence)


def _specification_completeness(category: str | None, states: dict, winners: dict, bound: set[str]) -> dict:
    required = get_category_schema(category, external=True).required_keys() if category else []
    return {
        "schema_required_total": len(required),
        "schema_required_present": sum(states.get(field) == "present" for field in required),
        "configuration_backed_required": sum(
            field in winners and winners[field].key in bound and winners[field].configuration_proof(field)
            for field in required
        ),
        "schema_required_missing_or_invalid": [field for field in required if states.get(field) != "present"],
    }


def _decision(blockers: list[dict]) -> dict:
    return {"eligible": not blockers, "blockers": blockers}


def _retail_capabilities(rows, values, winners, retail_status, display_blockers, publication_licence) -> tuple[dict, dict, dict]:
    blockers = list(display_blockers)
    if retail_status != "verified_exact_variant":
        blockers.append({"code": "retail_identity_not_verified", "field": "identity"})
    matched = []
    for row in rows:
        listing = row.record.retail_listing
        if listing is None or row.policy.kind not in {"oem", "authorized_feed"}:
            continue
        field = listing.identifier_field
        if (field in winners and winners[field].proof(field) and
                _identity_value(field, listing.identifier) == values[field]):
            matched.append((row, listing))
    cleared = [
        (row, listing) for row, listing in matched
        if not _display_blocker(row.policy, publication_licence, scope_tags=("commercial_offers",))
        and row.policy.permits("commercial_offers", scope_tags=("commercial_offers",))
    ]
    if not matched:
        blockers.append({"code": "exact_listing_evidence_required", "field": "retail_listing"})
    elif not cleared:
        blockers.append({"code": "listing_rights_not_cleared", "field": "retail_listing"})
    history_blockers = list(blockers)
    if not any(len(listing.observed_inr) >= 1 for _, listing in cleared):
        history_blockers.append({"code": "comparable_price_observations_required", "field": "price_history"})
    movement_blockers = list(blockers)
    if not any(len(listing.observed_inr) >= 2 for _, listing in cleared):
        movement_blockers.append({"code": "comparable_price_observations_required", "field": "price_history"})
    return _decision(blockers), _decision(movement_blockers), _decision(history_blockers)


def _assess_capabilities(rows, verified, bound, values, states, winners, conflicts, retail_status,
                         publication_licence, answers, flags):
    material = set(CONFIG_IDENTITY) | set(CONFIGURATION_LABELS) | set(CATEGORY_MATERIAL_FIELDS.get(values["category"], ()))
    for row in rows:
        if row.record.configuration_review:
            material.update(row.record.configuration_review.material_fields)
    if "resolution_label" in material:
        material.update(("resolution_width_px", "resolution_height_px"))
    identity_conflict = any(item["field"] in material for item in conflicts)
    unresolved_region = any(row.record.configuration_review and
                            not row.record.configuration_review.regional_differences_resolved for row in rows)
    if identity_conflict or unresolved_region:
        verified = []
    identity_row = min(verified, key=lambda row: (-len(row.configuration_fields()), row.key), default=None)
    configuration = {
        "status": "conflicting" if identity_conflict else "verified_configuration" if identity_row else "unresolved",
        "key": identity_row.configuration_key() if identity_row else None,
        "product_family": values.get("product_family") or (values["model"] if identity_row else None),
        "manufacturer_model": values.get("manufacturer_model") or (values["model"] if identity_row else None),
        "defining_fields": list(identity_row.configuration_fields()) if identity_row else [],
        "reviews": [asdict(row.record.configuration_review) for row in rows if row.record.configuration_review],
    }
    display_blockers = []
    if not identity_row:
        code = ("conflicting_configuration_evidence" if identity_conflict else
                "material_regional_differences_unresolved" if unresolved_region else "configuration_identity_not_verified")
        display_blockers.append({"code": code, "field": "identity"})

    confirmed_specs, cleared_specs, withheld = {}, {}, []
    defining_fields = set(identity_row.configuration_fields() if identity_row else CONFIG_IDENTITY)
    schema = get_category_schema(values["category"], external=True) if values.get("category") else None
    required_fields = set(schema.required_keys()) if schema else set()
    core_fields = defining_fields | required_fields
    cleared_public_rows: list[tuple[str, _Row, tuple[str, ...]]] = []

    for field, row in sorted(winners.items()):
        retail_field = field in {"mpn", "gtin"}
        proven = row.key in bound and (
            row.proof(field)
            if field == "gtin"
            else row.proof(field, "exact_variant", "configuration")
            if field == "mpn"
            else row.configuration_proof(field)
        )
        scope_tags = (
            ("identity",)
            if field in (*IDENTITY, *CONFIGURATION_LABELS)
            else ("objective_specs", "required_specs" if field in core_fields else "optional_specs")
        )
        rights = _display_blocker(row.policy, publication_licence, field=field, scope_tags=scope_tags)
        if field in defining_fields and rights:
            display_blockers.append({"code": rights, "field": field})
        if not proven:
            withheld.append({"code": "exact_field_evidence_required" if retail_field else
                                     "configuration_field_evidence_required", "field": field})
        if rights:
            withheld.append({"code": rights, "field": field})
        if proven and not rights:
            cleared_public_rows.append((field, row, scope_tags))
        if field not in (*IDENTITY, *CONFIGURATION_LABELS) and proven:
            confirmed_specs[field] = values[field]
            if not rights:
                cleared_specs[field] = values[field]

    def recommendation_for(specs):
        return assess_specification_recommendation({
            "category": values["category"], "brand": values["brand"], "is_demo": False,
            "objective_specs": specs,
            "spec_field_states": {field: state if field in specs or state != "present" else "missing"
                                  for field, state in states.items()},
        }, answers, flags)

    evidence = recommendation_for(confirmed_specs) if identity_row else None
    recommendation = list(display_blockers)
    public_evidence = recommendation_for(cleared_specs) if identity_row and not display_blockers else None
    if evidence:
        recommendation.extend((public_evidence or evidence)["blockers"])
    offer, movement, history_display = _retail_capabilities(
        rows, values, winners, retail_status, display_blockers, publication_licence,
    )
    rec_only_blockers = [b for b in recommendation if b not in display_blockers]
    budget_rec_blockers = list(offer["blockers"]) + rec_only_blockers
    media_blockers = list(display_blockers)
    if not any(row.policy.permits("media", scope_tags=("media",)) for row in rows):
        media_blockers.append({"code": "media_rights_not_cleared", "field": "image"})
    editorial_blockers = list(display_blockers)
    if not any(row.policy.permits("editorial_content", scope_tags=("editorial",)) for row in rows):
        editorial_blockers.append({"code": "editorial_rights_not_cleared", "field": "editorial"})
    redistribution_blockers = list(display_blockers)
    for field, row, scope_tags in cleared_public_rows:
        if not row.policy.permits("third_party_redistribution", field=field, scope_tags=scope_tags):
            redistribution_blockers.append({"code": "redistribution_rights_not_cleared", "field": field})
    eligibility = {
        "search_and_discovery": _decision(display_blockers),
        "product_detail": _decision(display_blockers),
        "objective_specifications": _decision(display_blockers),
        "specification_comparison": _decision(display_blockers),
        "personalized_recommendations": {**_decision(recommendation), "configuration_evidence_assessment": evidence,
                                         "public_evidence_assessment": public_evidence},
        "verified_budget_recommendations": _decision(budget_rec_blockers),
        "verified_current_prices": offer,
        "retailer_offer_matching": offer,
        "retailer_purchase_links": offer,
        "price_movement_tracking": movement,
        "historical_price_display": history_display,
        "product_image": _decision(media_blockers),
        "editorial_evaluations": _decision(editorial_blockers),
        "third_party_redistribution": _decision(redistribution_blockers),
    }
    return configuration, eligibility, withheld


def _group_report(rows: list[_Row], publication_licence: str | None, answers: dict, mandatory_flags: dict) -> dict:
    verified = [row for row in rows if row.verified_configuration()]
    identifiers = ("mpn", "gtin")
    exact_links = {(field, row.values[field]) for row in verified if row.exact()
                   for field in identifiers if row.values[field] and row.proof(field)}
    bound = {row.key for row in verified}
    bound.update(row.key for row in rows if any(
        (field, row.values[field]) in exact_links and row.proof(field) for field in identifiers
    ))
    keys = sorted({key for row in rows for key in row.states})
    values, states, provenance, winners = {}, {}, {}, {}
    conflicts = []
    for key in keys:
        observations = sorted((row for row in rows if key in row.states),
                              key=lambda row: (row.key not in bound, _priority(row, key)))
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
            _field_provenance(row, key, row is winner, row.key in bound)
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

    category = values["category"]
    configuration, eligibility, withheld = _assess_capabilities(
        rows, verified, bound, values, states, winners, conflicts, identity_status, publication_licence, answers, mandatory_flags,
    )
    publication = eligibility["product_detail"]
    withheld_names = {item["field"] for item in withheld}

    anchors = sorted({key for row in rows for key in _anchors(row) if key[0] != "record"})
    issue_set = sorted({(issue["field"], issue["code"]) for row in rows for issue in row.issues})
    return {
        "candidate_key": _digest(anchors or sorted(_anchors(rows[0]))),
        "identity": {key: values[key] for key in IDENTITY},
        "identity_status": identity_status,
        "configuration_identity": configuration,
        "retail_identity_status": identity_status,
        "objective_specs": {key: value for key, value in values.items() if key not in (*IDENTITY, *CONFIGURATION_LABELS)},
        "spec_field_states": {key: state for key, state in states.items() if key not in (*IDENTITY, *CONFIGURATION_LABELS)},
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
        "specification_completeness": _specification_completeness(category, states, winners, bound),
        "eligibility": eligibility,
        "publication": {**publication, "withheld_fields": withheld,
                        "approved_fields": sorted(winners.keys() - withheld_names) if publication["eligible"] else [],
                        "output_licence": publication_licence},
    }


def dry_run(adapters: Iterable[ProductSourceAdapter], *, publication_licence: str | None = None,
            answers: dict | None = None, mandatory_flags: dict | None = None) -> dict:
    """Review up to ten records without opening a network or database connection."""
    if ((answers is not None and not isinstance(answers, dict)) or
            (mandatory_flags is not None and not isinstance(mandatory_flags, dict))):
        raise ValueError("Recommendation answers and mandatory flags must be objects")
    answers, mandatory_flags = answers or {}, mandatory_flags or {}
    rows, duplicates, denied, source_policies, fingerprints = [], [], [], {}, set()
    count = 0
    for adapter in adapters:
        policy = adapter.policy
        if policy.source_id in source_policies:
            raise ValueError("Supply one adapter per source ID")
        source_policies[policy.source_id] = _permission_report(policy)
        if not policy.can_normalize():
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
        (_group_report(group, publication_licence, answers, mandatory_flags)
         for group in _groups(sorted(rows, key=lambda row: row.key))),
        key=lambda candidate: candidate["candidate_key"],
    )
    return {
        "mode": "dry_run",
        "version": REPORT_VERSION,
        "records_inspected": count,
        "run_key": _digest([REPORT_VERSION, publication_licence, sorted(fingerprints), sorted(duplicates),
                            source_policies, answers, mandatory_flags]),
        "duplicate_record_keys": sorted(duplicates),
        "denied_sources": sorted(denied, key=lambda item: item["source_id"]),
        "source_permissions": source_policies,
        "recommendation_context": {"answers": answers, "mandatory_flags": mandatory_flags},
        "candidates": candidates,
    }
