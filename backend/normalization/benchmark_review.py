"""Compare controlled benchmark evidence and match it to reviewed pilot candidates."""

import re
from dataclasses import asdict

from backend.data.compat import configuration_observation
from backend.normalization.benchmark_sources import (
    MAX_OBSERVATIONS, MOBILE_RUN_CONDITIONS, BlenderOpenDataAdapter, MobileInferenceAdapter, _gpu_form,
)
from backend.normalization.public_sources import Snapshot


BENCHMARK_ADAPTERS = {
    "blender_submission": (BlenderOpenDataAdapter.policy, BlenderOpenDataAdapter.capture, BlenderOpenDataAdapter.normalize, 3),
    "blender_summary": (BlenderOpenDataAdapter.policy, BlenderOpenDataAdapter.capture_summary, BlenderOpenDataAdapter.normalize_summary, 1),
    "mobile_summary": (MobileInferenceAdapter.policy, MobileInferenceAdapter.capture, MobileInferenceAdapter.normalize, 1),
}


def _check_requests(requests):
    if not isinstance(requests, list) or len(requests) > MAX_OBSERVATIONS:
        raise ValueError("Invalid benchmark selection")
    selections = []
    for entry in requests:
        if not isinstance(entry, dict):
            raise ValueError("Invalid benchmark selection")
        adapter, key = entry.get("adapter"), entry.get("key")
        if not isinstance(adapter, str) or adapter not in BENCHMARK_ADAPTERS or not isinstance(key, str) or not key:
            raise ValueError("Invalid benchmark adapter or record key")
        selections.append((adapter, key))
    if len(set(selections)) != len(selections):
        raise ValueError("Duplicate benchmark selection")
    if sum(BENCHMARK_ADAPTERS[adapter][3] for adapter, _ in selections) > MAX_OBSERVATIONS:
        raise ValueError("Benchmark selection could exceed the observation limit")
    return selections


def capture_benchmarks(requests):
    """Fetch only the explicitly selected individual results or exact cohort summaries."""
    snapshots, failures = [], []
    for adapter, key in _check_requests(requests):
        policy, capture, _, _ = BENCHMARK_ADAPTERS[adapter]
        if not policy.permits("retrieval") or not policy.can_normalize():
            raise ValueError(f"Source permissions do not allow capture for {policy.source_id}")
        try:
            snapshot = capture(key)
        except (ValueError, OSError, KeyError, TypeError) as exc:
            failures.append({"adapter": adapter, "key": key, "reason": str(exc)})
        else:
            snapshots.append({"adapter": adapter, **asdict(snapshot)})
    return {"snapshots": snapshots, "failures": failures}


def replay_benchmarks(cache):
    entries = cache["snapshots"]
    _check_requests([*entries, *cache.get("failures", ())])
    observations = []
    for entry in sorted(entries, key=lambda item: (item["adapter"], item["key"])):
        payload = dict(entry)
        policy, _, normalize, _ = BENCHMARK_ADAPTERS[payload.pop("adapter")]
        if not policy.can_normalize():
            raise ValueError(f"Source permissions do not allow replay for {policy.source_id}")
        observations.extend(normalize(Snapshot(**payload)))
    return observations


def _comparison_key(observation):
    common = (observation.source_id, observation.benchmark, observation.version, observation.workload,
              observation.workload_revision, observation.scenario, observation.backend, observation.metric,
              observation.unit, observation.direction, observation.evidence.scope, observation.hardware_type)
    if not all(common):
        return None
    conditions, software = observation.conditions, observation.software
    if observation.source_id == "blender-open-data":
        if observation.hardware_type == "gpu_unspecified":
            return None
        build = (software.get("version"), software.get("build"), software.get("os"),
                 conditions.get("script_checksum"), conditions.get("time_limit"))
        if not all(build):
            return None
        if observation.hardware_type == "laptop_gpu":
            power = _power_profile(observation.configuration)
            if power is None:
                return None
            build += power
        elif observation.hardware_type == "cpu":
            threads = observation.configuration.get("num_cpu_threads")
            if type(threads) is not int or threads < 1:
                return None
            build += (threads,)
        return common + build
    if observation.source_id != "mlcommons-mobile-v4":
        return None
    run = tuple(conditions.get(key) for key in MOBILE_RUN_CONDITIONS)
    if conditions.get("division") != "closed" or not all(run):
        return None
    return common + (observation.source_revision, *run, software)


def comparable(left, right):
    """Use exact comparison keys. Cross-version equivalence requires a separate review."""
    key = _comparison_key(left)
    return key is not None and key == _comparison_key(right)


def _verified_field(candidate, field, value):
    states = candidate.get("spec_field_states", {}) | candidate.get("identity_field_states", {})
    if (candidate["configuration_identity"]["status"] != "verified_configuration"
            or states.get(field, "present") != "present"):
        return None
    return value if any(configuration_observation(item, value)
                        for item in candidate["field_provenance"].get(field, ())) else None


def _verified_spec(candidate, field):
    return _verified_field(candidate, field, candidate["objective_specs"].get(field))


def _name(value):
    return " ".join(str(value or "").casefold().split())


def _gpu_name(value):
    return re.sub(r"\s+(?:laptop gpu|[1-9]\d*\s*gb\s+gddr\d+x?)\b", "", _name(value)).strip()


def _power_profile(fields):
    watts, profile = fields.get("gpu_power_limit_w"), fields.get("gpu_power_profile")
    if type(watts) in (int, float) and 0 < watts <= 500 and isinstance(profile, str) and profile.strip():
        return watts, _name(profile)
    return None


def _match_component(observation, entry):
    row = entry["consolidated"]
    if row["identity"]["category"] != "laptops":
        return "not_applicable", "component_category_mismatch"
    if observation.hardware_type == "cpu":
        if _name(observation.hardware) != _name(_verified_spec(row, "processor")):
            return "rejected", "processor_model_mismatch"
        return "ambiguous", "processor_run_configuration_unverified"
    gpu = _verified_spec(row, "gpu")
    if _gpu_name(observation.hardware) != _gpu_name(gpu):
        return "rejected", "gpu_model_mismatch"
    if observation.hardware_type == "desktop_gpu":
        return "rejected", "desktop_gpu_is_a_different_component"
    component = entry.get("component_reference", {})
    form = component.get("fields", {}).get("form_factor")
    component_form = any(item.get("selected") and item.get("scope") == "component"
                         and item.get("normalized_value") == "Laptop GPU"
                         for item in component.get("field_provenance", {}).get("form_factor", ()))
    laptop_evidenced = (form == "Laptop GPU" and component_form) or _gpu_form(gpu) == "laptop_gpu"
    if observation.hardware_type != "laptop_gpu" or not laptop_evidenced:
        return "ambiguous", "laptop_gpu_form_factor_unverified"
    observed_power = _power_profile(observation.configuration)
    candidate_power = _power_profile({field: _verified_spec(row, field)
                                      for field in ("gpu_power_limit_w", "gpu_power_profile")})
    if observed_power is None or candidate_power is None:
        return "ambiguous", "laptop_gpu_power_profile_unverified"
    if observed_power != candidate_power:
        return "rejected", "laptop_gpu_power_profile_differs"
    return "matched_component", "verified_gpu_model_form_and_power_profile"


def _match_device(observation, entry):
    row = entry["consolidated"]
    if row["identity"]["category"] != "smartphones":
        return "not_applicable", "device_category_mismatch"
    values, config = row["identity"], row["configuration_identity"]
    model = _name(values.get("model"))
    brand = _name(values.get("brand"))
    device_name = _name(observation.configuration.get("device_model"))
    if not device_name:
        return "ambiguous", "benchmark_device_model_missing"
    if device_name not in {model, f"{brand} {model}"}:
        return "rejected", "device_model_differs"
    expected = {
        "manufacturer_model": _verified_field(row, "manufacturer_model", config.get("manufacturer_model")),
        "region_code": _verified_field(row, "region_code", values.get("region_code")),
        "ram_gb": _verified_spec(row, "ram_gb"),
        "storage_gb": _verified_spec(row, "storage_gb"),
        "processor": _verified_spec(row, "processor"),
    }
    observed = {**observation.configuration, "processor": observation.hardware}
    for field, value in expected.items():
        if value and observed.get(field) and _name(value) != _name(observed[field]):
            return "rejected", "device_configuration_differs"
    if (config["status"] != "verified_configuration"
            or not all(value and observed.get(field) for field, value in expected.items())):
        return "ambiguous", "exact_device_configuration_unverified"
    return "matched_configuration", "verified_device_model_market_and_configuration"


def match_observation(observation, candidate):
    """Return a match decision without promoting the benchmark to a catalogue fact."""
    if observation.evidence.scope == "component":
        return _match_component(observation, candidate)
    if observation.evidence.scope in {"configuration", "exact_variant"} and observation.hardware_type == "mobile_device":
        return _match_device(observation, candidate)
    return "rejected", "unsupported_benchmark_evidence_scope"
