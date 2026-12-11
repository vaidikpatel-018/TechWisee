"""Map reviewed catalogue observations into a versioned, private staging plan."""

from dataclasses import dataclass

from backend.categories.spec_schemas import get_category_schema
from backend.data.compat import (
    EXTERNAL_CAPABILITY_VERSION,
    EXTERNAL_CATALOGUE_PREFIX,
    EXTERNAL_CATALOGUE_VERSION,
    SCHEMA_VERSION_STEP2B,
    configuration_observation,
)
from backend.db.gtin import normalize_gtin
from backend.engine.recommender import assess_specification_recommendation
from backend.normalization.ingestion import CONFIGURATION_LABELS, IDENTITY, _digest
from backend.normalization.sources import check_permission_decisions


PUBLIC_CAPABILITIES = ("search_and_discovery", "product_detail", "specification_comparison")
STAGING_USES = ("local_storage", "normalization")


@dataclass(frozen=True)
class CatalogueCandidate:
    anchor: str
    source_id: str
    variant_id: str
    digest: str
    family_name: str
    identity: dict
    values: dict
    public_values: dict
    current_evidence: dict
    snapshot: dict
    storage_blockers: tuple[str, ...]
    activation_blockers: tuple[str, ...]

    @property
    def stage_key(self):
        return f"{EXTERNAL_CATALOGUE_VERSION}:stage:{self.digest}"


def _permits(policy, use, *, field=None, scope_tags=()):
    return check_permission_decisions(
        policy.get("decisions", {}), use, field=field, scope_tags=scope_tags,
    )


def _earliest_expiration(policies, source_ids, uses):
    stamps = []
    for sid in source_ids:
        decisions = (policies.get(sid) or {}).get("decisions") or {}
        for use in uses:
            dec = decisions.get(use) or {}
            exp = dec.get("expires_at")
            if isinstance(exp, str) and exp.strip():
                stamps.append(exp.strip())
    return min(stamps) if stamps else None


def _selected(row, field, value, *, exact=False, allow_family=False):
    if value is None:
        return None
    for item in row["field_provenance"].get(field, ()):
        allowed_scope = allow_family or item.get("scope") in ("configuration", "exact_variant")
        if (allowed_scope and item.get("verified_at") and configuration_observation(item, value)
                and (not exact or item.get("exact_variant_evidence") is True)):
            return item
    return None


def _source_record(row):
    anchors = sorted({(item["source_id"], item["external_record_key"])
                      for observations in row["field_provenance"].values() for item in observations})
    if not anchors:
        return None
    source_id, record_key = anchors[0]
    return f"{source_id}:{record_key}"


def _without_retrieval_times(value):
    # Rights, evidence timestamps and upstream revisions remain part of the input identity.
    if isinstance(value, dict):
        return {key: _without_retrieval_times(item) for key, item in value.items() if key != "retrieved_at"}
    if isinstance(value, list):
        return [_without_retrieval_times(item) for item in value]
    return value


def _map_candidate(entry, policies):
    row = entry.get("consolidated", entry)
    observed_identity, configuration = row["identity"], row["configuration_identity"]
    verified = configuration["status"] == "verified_configuration" and bool(configuration.get("key"))
    identity = dict(observed_identity)
    family_reference = entry.get("family_reference", {})
    if not verified:
        for label, field in (("brand", "brand"), ("model", "product_family")):
            value = family_reference.get("identity", {}).get(field)
            observations = family_reference.get("identity_provenance", {}).get(field, ())
            if value and not identity[label] and any(
                item["selected"] and item["normalized_value"] == value and item["scope"] == "family"
                for item in observations
            ):
                identity[label] = value
    anchor = entry.get("anchor") or _source_record(row)
    category, brand, model = (identity[field] for field in ("category", "brand", "model"))
    if not anchor or not category or not brand or not model:
        return None
    source_id, _ = anchor.split(":", 1)
    schema = get_category_schema(category, external=True)
    family = configuration.get("product_family") or model
    limits = ((brand, 80), (model, 180), (f"{brand} {model}", 240), (family, 160),
              (configuration.get("manufacturer_model"), 80), (identity.get("mpn"), 80),
              (identity.get("region_code"), 16))
    if any(value is not None and (len(value) > limit or "\x00" in value) for value, limit in limits):
        return None

    provenance = row["field_provenance"]
    source_ids = {item["source_id"] for items in provenance.values() for item in items} | {source_id}
    for kind in ("family_reference", "component_reference"):
        reference = entry.get(kind, {})
        for group in ("field_provenance", "identity_provenance"):
            source_ids.update(item["source_id"] for items in reference.get(group, {}).values() for item in items)
    source_ids.update(entry.get("sources_contributing", ()))
    permissions = {key: policies.get(key, {}) for key in sorted(source_ids)}
    storage_blockers = tuple(f"{use}_not_cleared:{key}" for key, policy in permissions.items()
                             for use in STAGING_USES if not _permits(policy, use))

    retail_status = row["retail_identity_status"]
    retail_exact = retail_status == "verified_exact_variant" and verified
    fields = schema.field_map()
    required_set = set(schema.required_keys())
    identity_values = {**identity, "manufacturer_model": configuration.get("manufacturer_model"),
                       "product_family": configuration.get("product_family")}
    current = {}
    if verified:
        for key, value in (row["objective_specs"] | identity_values).items():
            if key == "gtin" and not retail_exact:
                continue
            if key in fields and row["spec_field_states"].get(key) != "present":
                continue
            item = _selected(row, key, value, exact=retail_exact if key in ("mpn", "gtin") else False,
                             allow_family=key in ("brand", "category", "model", *CONFIGURATION_LABELS))
            if item is not None:
                current[key] = item
    retail_exact = retail_exact and any(
        key in current and current[key].get("exact_variant_evidence") is True
        for key in ("mpn", "gtin")
    )
    approval = row["publication"]
    approved = set(approval["approved_fields"])

    def _scope_tags(field_key: str) -> tuple[str, ...]:
        if field_key in (*IDENTITY, *CONFIGURATION_LABELS):
            return ("identity",)
        return ("objective_specs", "required_specs" if field_key in required_set else "optional_specs")

    def _field_permits(field_key: str, item: dict, use: str) -> bool:
        return _permits(permissions[item["source_id"]], use, field=field_key, scope_tags=_scope_tags(field_key))

    public_evidence = {
        key: item for key, item in current.items()
        if key in approved and _field_permits(key, item, "factual_spec_citation")
        and _field_permits(key, item, "first_party_catalog_display")
    }
    evidence = {key: item["normalized_value"] for key, item in current.items() if key in fields}
    public_specs = {key: item["normalized_value"] for key, item in public_evidence.items() if key in fields}

    def projection(specs, observations):
        states = {key: row["spec_field_states"].get(key, "missing") for key in fields}
        for key, state in states.items():
            if state == "present" and key not in specs:
                states[key] = "missing"
        capabilities = {key: value for key, value in specs.items() if fields[key].data_type == "bool"}
        ids = {key: observations[key]["normalized_value"] if key in observations else None
               for key in ("manufacturer_model", "mpn", "gtin", "region_code")}
        gtin = normalize_gtin(str(observations["gtin"]["raw_value"])) if ids["gtin"] else {}
        return {"objective_specs": specs, "spec_field_states": states, "capabilities": capabilities,
                "manufacturer_model_number": ids["manufacturer_model"], "mpn": ids["mpn"],
                "region_code": ids["region_code"], **dict.fromkeys(("gtin_14", "gtin_raw", "gtin_format")), **gtin}

    projected = projection(evidence, current)
    visible = projection(public_specs, public_evidence)
    # A public row must not advertise exact retail identity while hiding the checked retail identifier.
    visible_retail = retail_exact and any(
        key in public_evidence and public_evidence[key].get("exact_variant_evidence") is True
        for key in ("mpn", "gtin")
    )
    blockers = {f"{item['code']}:{item['field']}" for item in approval["blockers"]}
    if not verified:
        blockers.add("configuration_identity_not_verified")
    if projected["region_code"] != "IN":
        blockers.add("indian_configuration_evidence_required")
    for field in {"category", "brand", "model", "region_code", *configuration.get("defining_fields", ())}:
        if field not in public_evidence:
            blockers.add(f"defining_field_without_public_evidence:{field}")
    for field in schema.required_keys():
        if field not in public_specs:
            blockers.add(f"required_spec_without_public_configuration_evidence:{field}")
    for capability in PUBLIC_CAPABILITIES:
        if row["eligibility"][capability]["eligible"] is not True:
            blockers.add(f"capability_blocked:{capability}")

    conflicts = row["quarantine"] + [item for item in entry.get("quarantine", ()) if item not in row["quarantine"]]
    if conflicts:
        blockers.add("unresolved_quarantine")
    assessment = assess_specification_recommendation({
        "category": category, "brand": brand, "is_demo": False, **visible,
    }, {}, {})
    can_list = not blockers
    elig = row["eligibility"]

    def _cap_eligible(name: str) -> bool:
        return bool(can_list and elig.get(name, {}).get("eligible") is True)

    redistribution_ok = bool(
        can_list
        and elig.get("third_party_redistribution", {}).get("eligible") is True
        and public_evidence
        and all(_field_permits(field, item, "third_party_redistribution") for field, item in public_evidence.items())
    )
    publication_capabilities = {
        "search_and_discovery": can_list,
        "product_detail": can_list,
        "objective_specifications": can_list,
        "specification_comparison": can_list,
        "personalized_recommendations": bool(_cap_eligible("personalized_recommendations") and assessment["evidence_eligible"]),
        "verified_budget_recommendations": bool(_cap_eligible("verified_budget_recommendations") and assessment["evidence_eligible"]),
        "verified_current_prices": _cap_eligible("verified_current_prices"),
        "historical_price_display": _cap_eligible("historical_price_display"),
        "price_movement_tracking": _cap_eligible("price_movement_tracking"),
        "retailer_offer_matching": _cap_eligible("retailer_offer_matching"),
        "retailer_purchase_links": _cap_eligible("retailer_purchase_links"),
        "product_image": _cap_eligible("product_image"),
        "editorial_evaluations": _cap_eligible("editorial_evaluations"),
        "third_party_redistribution": redistribution_ok,
    }
    public_source_ids = {item["source_id"] for item in public_evidence.values()}
    capability_source_ids = {
        "commercial_offers": sorted(
            sid for sid, policy in permissions.items()
            if _permits(policy, "commercial_offers", scope_tags=("commercial_offers",))
        ),
        "media": sorted(
            sid for sid, policy in permissions.items()
            if _permits(policy, "media", scope_tags=("media",))
        ),
        "editorial_content": sorted(
            sid for sid, policy in permissions.items()
            if _permits(policy, "editorial_content", scope_tags=("editorial",))
        ),
    }
    capability_expirations = {
        "listing": _earliest_expiration(
            permissions, public_source_ids, ("factual_spec_citation", "first_party_catalog_display", "public_display"),
        ),
        "third_party_redistribution": _earliest_expiration(
            permissions, public_source_ids, ("third_party_redistribution", "redistribution"),
        ),
        "commercial_offers": _earliest_expiration(permissions, source_ids, ("commercial_offers",)),
        "product_image": _earliest_expiration(permissions, source_ids, ("media",)),
        "editorial_evaluations": _earliest_expiration(permissions, source_ids, ("editorial_content",)),
    }
    snapshot = {
        "version": EXTERNAL_CATALOGUE_VERSION, "capability_version": EXTERNAL_CAPABILITY_VERSION,
        "anchor": anchor, "identity": observed_identity, "staging_identity": identity,
        "configuration": configuration,
        "retail_identity_status": retail_status, "source_permissions": permissions, "field_provenance": provenance,
        "objective_specs": row["objective_specs"], "spec_field_states": row["spec_field_states"],
        "publication": approval, "capabilities": row["eligibility"],
        "publication_capabilities": publication_capabilities,
        "capability_source_ids": capability_source_ids,
        "capability_expirations": capability_expirations,
        "permitted_public_fields": sorted(public_evidence.keys()),
        "quarantine": conflicts,
        "indian_market_evidence": entry.get("indian_market_evidence", provenance.get("region_code", [])),
        "family_reference": entry.get("family_reference", {}), "component_reference": entry.get("component_reference", {}),
        "public_activation_blockers": sorted(blockers),
        "default_recommendation": {"evidence_coverage": assessment["evidence_coverage"],
                                   "eligible": can_list and assessment["evidence_eligible"]},
    }
    market_keys = (
        "original_product_id", "retailer_sku", "price", "price_type", "mrp_inr",
        "price_observation_date", "price_source_id", "price_retailer", "price_url",
        "price_conditionality", "price_evidence_tier", "availability", "availability_checked",
    )
    if any(key in entry for key in ("original_product_id", "price_observation_date", "price_evidence_tier", "availability")):
        snapshot["market_observation"] = {key: entry.get(key) for key in market_keys if key in entry}
    for projection, exact in ((projected, retail_exact), (visible, visible_retail)):
        projection["variant_identity_status"] = (
            "verified_exact_variant" if exact else "provisional_spec_match" if verified else "ambiguous"
        )
    visible["public_attribution"] = {key: {name: item[name] for name in (
        "source_id", "source_url", "scope", "revision", "licence", "attribution",
    )} for key, item in public_evidence.items()}
    snapshot["projection_checksums"] = {"staged": _digest(projected), "public": _digest(visible)}
    digest = _digest(_without_retrieval_times(snapshot))
    return CatalogueCandidate(anchor, source_id, EXTERNAL_CATALOGUE_PREFIX + _digest(anchor)[:48], digest, family, identity,
                              projected, visible, current, snapshot, storage_blockers, tuple(sorted(blockers)))


def map_catalogue(review):
    """Consume the existing local normalization or fusion report without contacting storage."""
    candidates, unrepresented = [], list(review.get("blocked_candidates", ()))
    for entry in review["candidates"]:
        candidate = _map_candidate(entry, review["source_permissions"])
        if candidate is None:
            unrepresented.append({"anchor": entry.get("anchor") or _source_record(entry),
                                  "reason": "missing_or_invalid_storage_identity"})
        else:
            candidates.append(candidate)
    ids = {item.variant_id for item in candidates}
    if len(ids) != len(candidates):
        raise ValueError("Multiple candidates claim the same source identity")
    return sorted(candidates, key=lambda item: item.variant_id), unrepresented


def mapping_preview(candidates, unrepresented):
    rows = [{
        "anchor": item.anchor, "variant_id": item.variant_id,
        "model": f"{item.identity['brand']} {item.identity['model']}" if item.identity["model"].isdecimal()
        else item.identity["model"],
        "configuration_status": item.snapshot["configuration"]["status"],
        "retail_identity_status": item.snapshot["retail_identity_status"],
        "storage_retail_status": item.values["variant_identity_status"],
        "configuration_spec_count": len(item.values["objective_specs"]),
        "can_stage": not item.storage_blockers,
        "can_activate": not item.storage_blockers and not item.activation_blockers,
        "storage_blockers": list(item.storage_blockers), "activation_blockers": list(item.activation_blockers),
    } for item in sorted(candidates, key=lambda item: item.anchor)]
    return {"mode": "dry_run", "schema_version": SCHEMA_VERSION_STEP2B, "schema_changes_required": 0,
            "representable": len(rows), "can_stage": sum(row["can_stage"] for row in rows),
            "can_activate": sum(row["can_activate"] for row in rows),
            "unrepresented": unrepresented, "candidates": rows}
