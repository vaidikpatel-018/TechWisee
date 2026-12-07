"""Stage bounded public records alongside reviewed catalogue configurations."""

import json
import re
from collections import Counter
from dataclasses import asdict
from pathlib import Path

from backend.categories.spec_schemas import get_category_schema
from backend.engine.recommender import assess_specification_recommendation
from backend.normalization.ingestion import (
    CONFIG, _digest, _display_blocker, _field_provenance, _group_report, _key,
    _normalize, _permission_report,
)
from backend.normalization.public_sources import ADAPTERS, LIMIT, Snapshot
from backend.normalization.sources import FieldEvidence


MAX_CANDIDATES = 10
MAX_CACHE_BYTES = 2_000_000
# Family evidence can describe a staged family, without creating a RAM/storage pairing.
FAMILY_ONLY = {"ram_gb", "storage_gb", "processor", "gpu", "storage_tb_advertised"}
COMPONENT_FACTS = ("architecture", "form_factor", "gpu_vram_gb", "gpu_vram_type",
                   "gpu_bandwidth_gb_s", "gpu_power_lower_w", "gpu_power_upper_w")


def read_json(path, limit=MAX_CACHE_BYTES):
    with Path(path).open("rb") as handle:
        data = handle.read(limit + 1)
    if len(data) > limit:
        raise ValueError("Fusion input exceeded its byte limit")
    return json.loads(data)


def capture_sources(requests, cache_path):
    """Capture selected public inputs once. Subsequent runs use the resulting cache."""
    if cache_path.exists():
        raise ValueError("Use a new cache path to retrieve again")
    if not isinstance(requests, list) or not 0 < len(requests) <= LIMIT:
        raise ValueError("Supply a bounded list of public-source requests")
    entries, failures = [], []
    for request in requests:
        params = dict(request)
        source = params.pop("source")
        if source not in ADAPTERS:
            raise ValueError("Unknown public source")
        try:
            snap = ADAPTERS[source].capture(**params)
            ADAPTERS[source].normalize(snap)
        except (ValueError, KeyError, TypeError) as exc:
            failures.append({"source": source, "key": params.get("key"), "reason": str(exc)})
        else:
            entries.append({"source": source, **asdict(snap)})
    cache = {"snapshots": entries, "failures": failures}
    data = json.dumps(cache, indent=2, sort_keys=True, ensure_ascii=True, allow_nan=False)
    if len(data) > MAX_CACHE_BYTES:
        raise ValueError("Public-source cache exceeded its byte limit")
    with cache_path.open("x", encoding="utf-8") as handle:
        handle.write(data + "\n")
    return cache


def _reference(source, record):
    return f"{source}:{record.external_record_key}"


def _canon(value):
    return " ".join(str(value).casefold().split()) if value is not None else ""


def _same(a, b):
    return bool(_canon(a)) and _canon(a) == _canon(b)


def _same_observation(field, a, b):
    if field == "processor":
        a, b = (_canon(value).replace("google tensor ", "tensor ", 1) for value in (a, b))
    if field == "display_panel_or_finish":
        a, b = (re.sub(r"[\s-]", "", _canon(value)) for value in (a, b))
    return _same(a, b)


def _camera_agreement(a, b):
    lens = re.compile(r"(\d+(?:\.\d+)?)\s*mp\s*\(?\s*(ultra[ -]?wide|wide|main|front|telephoto)\b")

    def lenses(value):
        aliases = {"wide": "main", "ultra-wide": "ultrawide", "ultra wide": "ultrawide"}
        return {aliases.get(role, role): float(mp) for mp, role in lens.findall(_canon(value))}

    left, right = lenses(a), lenses(b)
    shared = left.keys() & right.keys()
    if not shared:
        return "alternate_description"
    return "corroborated_lens_resolutions" if all(left[role] == right[role] for role in shared) else "conflict"


def _product_label(row):
    label = _canon(row.values["model"] or row.values.get("product_family"))
    brand = _canon(row.values["brand"])
    return label.removeprefix(f"{brand} ") if brand else label


def _meta(row):
    return row.record.fields.get("source_metadata", {})


def _ids(row):
    return {_canon(value) for value in [row.values.get("manufacturer_model"),
             *_meta(row).get("model_ids", []), *_meta(row).get("catalogue_codes", [])] if _canon(value)}


def _codenames(row):
    if row.policy.source_id == "lineageos":
        return {row.record.external_record_key}
    return {_canon(value).split("/")[0] for value in _meta(row).get("codenames", []) if _canon(value)}


def _match(anchor, other, link):
    a, b = anchor.values, other.values
    if not _same(a["category"], b["category"]):
        return None, []
    same_brand = _same(a["brand"], b["brand"])
    same_market = _same(a["region_code"], b["region_code"])
    differences = [field for field in ("processor", "gpu", "ram_gb", "storage_gb", "region_code")
                   if a.get(field) is not None and b.get(field) is not None and not _same_observation(field, a[field], b[field])]
    same_retail = any(_same(a[field], b[field]) and anchor.proof(field) and other.proof(field)
                      for field in ("gtin", "mpn"))
    if same_retail and (same_brand and same_market and anchor.exact() and other.exact()):
        return ("conflicting", differences) if differences else ("verified_retail_variant", [])
    if same_retail and (differences or (a["brand"] and b["brand"] and not same_brand)):
        return "conflicting", differences or ["brand"]
    designation = _ids(anchor) & _ids(other)
    if (same_brand and same_market and designation and anchor.verified_configuration() and other.verified_configuration()):
        material = set(anchor.configuration_fields()) | set(other.configuration_fields())
        material -= {"model", "product_family", "manufacturer_model"}
        if all(_same(a.get(field), b.get(field)) for field in material):
            return "verified_configuration", []
        if differences:
            return "incompatible_configuration", differences
        return "ambiguous", []
    label_match = _same(_product_label(anchor), _product_label(other))
    codename = _codenames(anchor) & _codenames(other)
    no_brand_conflict = same_brand or not (a["brand"] and b["brand"])
    if no_brand_conflict and ((same_brand and designation) or (label_match and (codename or link))):
        if a["region_code"] and b["region_code"] and not same_market:
            return "incompatible_configuration", ["region_code"]
        if differences:
            return "family_with_configuration_differences", differences
        return "product_family", []
    return ("provisional", differences) if same_brand and label_match else (None, [])


def _gpu_model(value):
    match = re.search(r"\b(?:geforce\s+)?((?:rtx|gtx)\s+\d{4}(?:\s+(?:ti|super))?)\b",
                      _canon(value))
    return match[1] if match else None


def _component_match(anchor, row):
    if anchor.values["category"] != "laptops" or not anchor.configuration_proof("gpu"):
        return False
    device_gpu, component = _canon(anchor.values.get("gpu")), row.record.fields
    model = _gpu_model(component.get("name"))
    vram = re.search(r"\b(\d+)\s*gb\b", device_gpu)
    memory_type = re.search(r"\bgddr\d+x?\b", device_gpu)
    return bool(model and model == _gpu_model(device_gpu) and component.get("manufacturer") == "NVIDIA"
                and "nvidia" in device_gpu and component.get("form_factor") == "Laptop GPU"
                and vram and int(vram[1]) == component.get("gpu_vram_gb")
                and (not memory_type or _same(memory_type[0], component.get("gpu_vram_type"))))


def _observation(row, field, selected, *, component=False):
    if not component:
        return _field_provenance(row, field, selected, False)
    evidence = row.record.evidence[field]
    return {
        "source_id": row.policy.source_id, "external_record_key": row.record.external_record_key,
        "revision": row.record.revision, "retrieved_at": row.record.retrieved_at,
        "source_url": evidence.source_url, "source_locator": evidence.locator,
        "normalized_value": row.record.fields[field], "scope": "component",
        "selected": selected, "licence": row.policy.licence, "attribution": row.policy.attribution,
    }


def _resolve(fields, rows, *, component=False):
    values, observations, conflicts = {}, {}, []
    for field in sorted(fields):
        contributing = ([(row, row.record.fields[field]) for row in rows if field in row.record.evidence]
                        if component else [(row, row.values[field]) for row in rows
                                           if row.states.get(field) == "present"])
        if not contributing:
            continue
        distinct = {_canon(value) for _, value in contributing}
        # Equal-scope conflict remains unresolved. A family observation cannot
        # replace configuration evidence, even when it has more populated fields.
        winner = None
        if len(distinct) == 1:
            winner, value = min(contributing, key=lambda pair: (
                not pair[0].policy.upstream_reviewed, pair[0].policy.source_id, pair[0].key
            ))
            values[field] = value
        else:
            conflicts.append({"field": field, "code": "conflicting_observations",
                              "scope": "component" if component else "family"})
        observations[field] = [_observation(row, field, row is winner, component=component)
                               for row, _ in contributing]
    return values, observations, conflicts


def _coverage(category, specs, context):
    if not category:
        return None
    return assess_specification_recommendation({
        "category": category, "is_demo": False, "objective_specs": specs,
        "spec_field_states": {name: "present" for name, value in specs.items() if value is not None},
    }, context.get("answers") or {}, context.get("mandatory_flags") or {})


def _counts(category, specs):
    schema = get_category_schema(category, external=True)
    required = schema.required_keys()
    return {
        "required_present": sum(specs.get(field) is not None for field in required),
        "required_total": len(required),
        "objective_present": sum(specs.get(field) is not None for field in schema.field_map()),
        "objective_total": len(schema.field_map()),
        "missing_required": [field for field in required if specs.get(field) is None],
        "missing_optional": sorted(field for field in schema.field_map()
                                   if field not in required and specs.get(field) is None),
    }


def _candidate(anchor, staged, links, publication_licence, context):
    ref = _reference(anchor.policy.source_id, anchor.record)
    exact, family, component, matches, quarantine = [anchor], [], [], [], []
    category = anchor.values["category"]
    for other_ref, other in staged.items():
        if other_ref == ref:
            continue
        link = links.get((ref, other_ref))
        is_component = other.record.fields.get("component_type") == "gpu"
        if is_component:
            if _component_match(anchor, other):
                classification, differences = "component", []
                component.append(other)
            else:
                continue
        else:
            classification, differences = _match(anchor, other, link)
        if classification is None:
            continue
        matches.append({"record": other_ref, "classification": classification,
                        "differing_fields": differences, "family_link": link,
                        "matched_fields": ["gpu_model", "laptop_form_factor", "gpu_vram_gb"] if is_component else sorted(
                            field for field in anchor.states.keys() & other.states.keys()
                            if anchor.states[field] == other.states[field] == "present"
                            and _same_observation(field, anchor.values[field], other.values[field]))})
        if classification in {"verified_configuration", "verified_retail_variant", "conflicting"}:
            exact.append(other)
        elif classification == "product_family":
            family.append(other)
        elif classification in {"incompatible_configuration", "family_with_configuration_differences"}:
            quarantine.append({"record": other_ref, "code": classification, "fields": differences})

    args = (publication_licence, context.get("answers") or {}, context.get("mandatory_flags") or {})
    baseline = _group_report([anchor], *args)
    record = _group_report(exact, *args)
    schema_fields = set(get_category_schema(category, external=True).field_map())
    base_specs, verified_specs = baseline["objective_specs"], record["objective_specs"]
    family_fields = schema_fields - FAMILY_ONLY
    family_values, family_provenance, family_conflicts = _resolve(family_fields, family)
    family_fill, alternate = {}, []
    for field, value in family_values.items():
        existing = verified_specs.get(field)
        if existing is not None:
            field_source = next(item for item in record["field_provenance"][field] if item["selected"])
            for observation in family_provenance[field]:
                observation["selected"] = False
            family_provenance[field].insert(0, field_source)
            if not _same_observation(field, existing, value):
                relation = _camera_agreement(existing, value) if field == "camera_label" else "conflict"
                if relation == "conflict":
                    family_conflicts.append({"field": field, "code": "family_and_anchor_disagree", "scope": "family"})
                else:
                    alternate.append({"field": field, "comparison": relation})
            continue
        if record["spec_field_states"].get(field) != "invalid":
            family_fill[field] = value

    # Family fields for a confirmed configuration remain separate from its specs.
    viewed_specs = dict(verified_specs)
    is_verified = record["configuration_identity"]["status"] == "verified_configuration"
    if not is_verified:
        viewed_specs.update(family_fill)
    family_identity, family_identity_provenance, family_identity_conflicts = _resolve(
        {"brand", "product_family"}, [anchor, *family] if not is_verified else family,
    )
    comp_values, comp_provenance, comp_conflicts = _resolve(COMPONENT_FACTS, component, component=True)
    component_policies = {row.policy.source_id: row.policy for row in component}
    approved_components = sorted(name for name, observations in comp_provenance.items()
                                 if any(item["selected"] and not _display_blocker(
                                     component_policies[item["source_id"]], publication_licence) for item in observations)
                                 and record["publication"]["eligible"])
    new_fields = sorted(name for name, value in viewed_specs.items() if base_specs.get(name) is None and value is not None)
    contributions = {}
    for field in new_fields:
        observations = (family_provenance[field] if field in family_fill else record["field_provenance"][field])
        winner = next(item for item in observations if item["selected"])
        contributions.setdefault(winner["source_id"], []).append(field)
    pooled = [*exact, *family, *component]
    source_rows = {row.policy.source_id: row.policy for row in pooled}
    return {
        "anchor": ref, "consolidated": record, "matches": matches,
        "sources_contributing": sorted(source_rows),
        "initial_specification_completeness": _counts(category, base_specs),
        "enriched_specification_completeness": _counts(category, viewed_specs),
        "completeness_scope": "configuration" if is_verified else "staged_family",
        "new_specification_fields": new_fields,
        "new_specification_fields_by_source": contributions,
        "initial_recommendation_evidence": (
            (baseline["eligibility"]["personalized_recommendations"]["configuration_evidence_assessment"]
             or _coverage(category, {}, context))
            if is_verified else _coverage(category, base_specs, context)),
        "enriched_recommendation_evidence": (
            record["eligibility"]["personalized_recommendations"]["configuration_evidence_assessment"]
            if is_verified else _coverage(category, viewed_specs, context)),
        "recommendation_assessment_scope": "configuration" if is_verified else "staged_family",
        "family_reference": {
            "identity": family_identity,
            "identity_provenance": family_identity_provenance,
            "fields": family_fill,
            "field_provenance": family_provenance,
            "alternate_descriptions": alternate,
            "statement_metadata": [{"record": _reference(row.policy.source_id, row.record), "metadata": _meta(row)}
                                   for row in pooled if _meta(row) and row not in component],
        },
        "component_reference": {"fields": comp_values, "field_provenance": comp_provenance,
                                "approved_fields": approved_components},
        "quarantine": [*record["quarantine"], *quarantine, *family_conflicts,
                       *family_identity_conflicts, *comp_conflicts],
        "indian_market_evidence": [item for item in record["field_provenance"].get("region_code", [])
                                   if item["normalized_value"] == "IN"],
        "licences": {name: _permission_report(policy) for name, policy in sorted(source_rows.items())},
    }


def fuse(base_adapters, cache, plan, *, publication_licence=None, context=None):
    """Consolidate explicitly selected candidates using cached, reviewed inputs."""
    entries, failures = cache["snapshots"], cache.get("failures", [])
    anchors = plan["candidates"]
    if not isinstance(entries, list) or len(entries) + len(failures) > LIMIT:
        raise ValueError("Public record limit exceeded")
    if not isinstance(anchors, list) or not 0 < len(set(anchors)) == len(anchors) <= MAX_CANDIDATES:
        raise ValueError("Select up to ten unique candidate references")
    staged = {}

    def stage(policy, record):
        ref = _reference(policy.source_id, record)
        if ref in staged:
            raise ValueError("Duplicate fusion record reference")
        staged[ref] = _normalize(policy, record, _key(policy, record))

    base_records = set(anchors) | set(plan.get("reference_records", []))
    for adapter in base_adapters:
        if adapter.policy.can_normalize():
            for record in adapter.records():
                if _reference(adapter.policy.source_id, record) in base_records:
                    stage(adapter.policy, record)
    for entry in entries:
        payload = dict(entry)
        source = payload.pop("source")
        adapter = ADAPTERS[source]([Snapshot(**payload)])
        stage(adapter.policy, next(adapter.records()))
    if len(staged) > LIMIT:
        raise ValueError("Total product and component records exceeded the limit")
    staged = dict(sorted(staged.items()))
    known_failures = {f"{item['source']}:{item['key']}" for item in failures}
    links, unavailable_links = {}, []
    for link in plan.get("family_links", []):
        left, right = link["candidate"], link["record"]
        if left not in anchors or (right not in staged and right not in known_failures):
            raise ValueError("Unknown family link reference")
        FieldEvidence(link["evidence_url"], link["rationale"], "family")
        if right in staged:
            links[left, right] = link
        else:
            unavailable_links.append({"candidate": left, "record": right, "code": "source_record_unavailable"})
    market_links = plan.get("indian_family_evidence", {})
    if not isinstance(market_links, dict) or not market_links.keys() <= set(anchors):
        raise ValueError("Unknown candidate for Indian family evidence")
    for citation in market_links.values():
        FieldEvidence(citation, "Indian-market product family", "family")
    candidates, blocked = [], []
    for ref in sorted(anchors):
        anchor = staged.get(ref)
        if not anchor or not anchor.values["category"]:
            blocked.append({"anchor": ref, "reason": "no_supported_source_record"})
            continue
        candidate = _candidate(anchor, staged, links, publication_licence, context or {})
        if ref in market_links:
            candidate["indian_market_evidence"].append({
                "source_url": market_links[ref], "scope": "family", "bound_to_configuration": False,
            })
        candidates.append(candidate)
    policies = {row.policy.source_id: row.policy for row in staged.values()}
    share_alike = {source: policy.licence for source, policy in sorted(policies.items()) if "BY-SA" in policy.licence}
    return {
        "mode": "fusion_dry_run",
        "run_key": _digest(["fusion-v1", {name: row.key for name, row in staged.items()},
                            plan, publication_licence, context, failures]),
        "records_processed": len(staged),
        "product_records_processed": sum(row.record.fields.get("component_type") != "gpu" for row in staged.values()),
        "component_records_processed": sum(row.record.fields.get("component_type") == "gpu" for row in staged.values()),
        "retrieved_records_by_source": dict(sorted(Counter(entry["source"] for entry in entries).items())),
        "retrieval_failures": failures, "blocked_candidates": blocked, "candidates": candidates,
        "unavailable_family_links": unavailable_links,
        "source_permissions": {name: _permission_report(policy) for name, policy in sorted(policies.items())},
        "licensing": {
            "requested_output_licence": publication_licence,
            "share_alike_sources": share_alike,
            "mixed_adapted_output_blocked": len(set(share_alike.values())) > 1,
            "project_licence_changed": False,
        },
    }
