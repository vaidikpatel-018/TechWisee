"""Bounded, replayable measurements from two public benchmark sources."""

import json
import math
import re
from dataclasses import dataclass
from html.parser import HTMLParser
from urllib.parse import urlencode
from uuid import UUID

from backend.normalization.ingestion import _digest
from backend.normalization.public_sources import Snapshot, _key, _now, _object, fetch
from backend.normalization.sources import FieldEvidence, PermissionDecision, SourcePolicy, _timestamp


MAX_OBSERVATIONS = 30
BLENDER = "https://opendata.blender.org"
BLENDER_BACKENDS = {"CPU", "CUDA", "HIP", "METAL", "ONEAPI", "OPTIX"}
BLENDER_VERSION = re.compile(r"\d{1,2}\.\d{1,2}\.\d{1,2}")
MOBILE_REPO = "https://github.com/mlcommons/mobile_results_v4.0"
MOBILE_REVISION = "5a937a58465ebf4b38201fdf68ede35e99c29852"
MOBILE_RAW = f"https://raw.githubusercontent.com/mlcommons/mobile_results_v4.0/{MOBILE_REVISION}"
MOBILE_REPORTING = "https://github.com/mlcommons/policies/blob/master/MLPerf_Results_Messaging_Guidelines.adoc"
MOBILE_TASKS = {
    "image_classification": ("image_classification", "MobileNetEdgeTPU"),
    "image_classification_v2": ("image_classification_v2", "MobileNetV4-Conv-L"),
    "mobilenetEdgeTPU": ("image_classification", "MobileNetEdgeTPU"),
    "mobilenetV4": ("image_classification_v2", "MobileNetV4-Conv-L"),
}
MOBILE_RUN_CONDITIONS = ("samples_per_query", "target_qps", "min_duration (ms)", "min_query_count")


def _policy(source_id, licence, reference, attribution, redistribution):
    decisions = {
        "retrieval": ("allowed", "Retrieve selected bounded public observations"),
        "local_storage": ("allowed", "Retain source and measurement fields in an ignored pilot cache"),
        "normalization": ("allowed", "Normalize units and retain original readings with provenance"),
        "redistribution": ("allowed", redistribution),
        "public_display": ("not_assessed", "The current pilot assesses local staging only"),
    }
    return SourcePolicy(source_id, licence, frozenset({"inspect", "normalize"}), attribution, reference,
                        permissions={use: PermissionDecision(status, reference, rationale)
                                     for use, (status, rationale) in decisions.items()})


@dataclass(frozen=True)
class BenchmarkObservation:
    source_id: str
    record_id: str
    source_revision: str
    retrieved_at: str
    benchmark: str
    version: str | None
    workload: str
    workload_revision: str | None
    scenario: str
    metric: str
    value: float
    unit: str
    raw_value: float
    raw_unit: str
    direction: str
    hardware: str
    hardware_type: str
    backend: str | None
    software: dict
    configuration: dict
    conditions: dict
    evidence: FieldEvidence
    licence: str
    attribution: str
    policy_reference: str
    related_sources: tuple[str, ...] = ()


def _text(value):
    return value.strip() if isinstance(value, str) and value.strip() else None


def _required(value):
    label = _text(value)
    if label is None:
        raise ValueError("Missing benchmark record field")
    return label


def _positive(value):
    if (type(value) not in (int, float) or not 0 < value <= 1e15 or not math.isfinite(value)):
        raise ValueError("Missing or invalid benchmark measurement")
    return value


def _fields(data, names):
    return {key: data[key] for key in names if data.get(key) not in (None, "")}


def _benchmark_fetch(url):
    return fetch(url, hosts={"opendata.blender.org"})


def _mobile_fetch(url):
    return fetch(url, hosts={"raw.githubusercontent.com"})


class _BlenderPage(HTMLParser):
    def __init__(self):
        super().__init__()
        self.reading_raw = False
        self.raw = None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "script" and attrs.get("id") == "raw-benchmark-data" and attrs.get("type") == "application/json":
            if self.raw is not None:
                raise ValueError("Duplicate Blender benchmark payload")
            self.reading_raw = True

    def handle_data(self, data):
        if self.reading_raw:
            self.raw = data

    def handle_endtag(self, tag):
        if tag == "script":
            self.reading_raw = False


def _gpu_form(name):
    if re.search(r"\blaptop gpu\b", name, re.I):
        return "laptop_gpu"
    if re.fullmatch(r"NVIDIA GeForce RTX 5\d{3}(?: Ti| SUPER)?", name, re.I):
        return "desktop_gpu"
    return "gpu_unspecified"


class BlenderOpenDataAdapter:
    policy = _policy("blender-open-data", "CC0-1.0", f"{BLENDER}/download/",
                     "Blender Foundation and Blender Open Data contributors",
                     "CC0 applies to the public data. Retain the source citation for traceability.")

    @staticmethod
    def record_url(key):
        if not isinstance(key, str) or str(UUID(key)) != key:
            raise ValueError("Select one Blender benchmark UUID")
        return f"{BLENDER}/benchmarks/{key}/"

    @classmethod
    def capture(cls, key, *, get=_benchmark_fetch):
        page = _BlenderPage()
        page.feed(get(cls.record_url(key)).decode("utf-8"))
        page.close()
        if page.raw is None:
            raise ValueError("Blender page has no individual benchmark payload")
        rows = json.loads(page.raw)
        if not isinstance(rows, list) or not 1 <= len(rows) <= 3:
            raise ValueError("Select one Blender submission of up to three scenes")
        snapshot = Snapshot(key, f"sha256:{_digest(rows)}", _now(), rows)
        cls.normalize(snapshot)
        return snapshot

    @classmethod
    def normalize(cls, snapshot):
        _timestamp(snapshot.retrieved_at, "benchmark retrieval timestamp")
        url = cls.record_url(snapshot.key)
        rows = snapshot.payload
        if (not isinstance(rows, list) or not 1 <= len(rows) <= 3
                or snapshot.revision != f"sha256:{_digest(rows)}"):
            raise ValueError("Invalid Blender snapshot or content revision")
        observations = []
        for index, row in enumerate(rows):
            row = _object(row)
            scene, stats = _object(row.get("scene")), _object(row.get("stats"))
            device, system = _object(row.get("device_info")), _object(row.get("system_info"))
            version, script = _object(row.get("blender_version")), _object(row.get("benchmark_script"))
            devices = device.get("compute_devices")
            if not isinstance(devices, list) or len(devices) != 1:
                raise ValueError("Blender pilot requires a single measured compute device")
            backend = _required(device.get("device_type"))
            compute_device = _object(devices[0])
            if backend not in BLENDER_BACKENDS or backend != compute_device.get("type"):
                raise ValueError("Blender compute device requires a supported, matching backend")
            application_version = _required(version.get("version"))
            script_version = _required(script.get("label"))
            if not all(BLENDER_VERSION.fullmatch(label) for label in (application_version, script_version)):
                raise ValueError("Blender submission requires explicit application and script versions")
            hardware = _required(compute_device.get("name"))
            workload = _required(scene.get("label"))
            value = _positive(stats.get("samples_per_minute"))
            observations.append(BenchmarkObservation(
                cls.policy.source_id, f"{snapshot.key}#{index}", snapshot.revision, snapshot.retrieved_at,
                "Blender Open Data Cycles", script_version, workload,
                _text(scene.get("checksum")), "single_device", "render_throughput", value, "samples/min",
                value, "samples/min", "higher", hardware, "cpu" if backend == "CPU" else _gpu_form(hardware), backend,
                {"application": "Blender", "version": application_version,
                 "build": _text(version.get("build_hash")), "os": _text(system.get("system")),
                 "launcher_version": _text((row.get("benchmark_launcher") or {}).get("label"))},
                _fields(device, ("num_cpu_threads", "gpu_power_limit_w", "gpu_power_profile")),
                {**_fields(stats, ("time_limit", "time_for_samples", "number_of_samples")),
                 "test_timestamp": row.get("timestamp"), "script_checksum": script.get("checksum"),
                 "compute_device_count": 1},
                FieldEvidence(url, f"raw-benchmark-data[{index}].stats.samples_per_minute", "component"),
                cls.policy.licence, cls.policy.attribution, cls.policy.policy_reference,
            ))
        return observations

    @staticmethod
    def summary_url(key):
        device, version, backend, os_name = key.split("|")
        if (not re.fullmatch(r"[A-Za-z0-9 ()+-]{8,100}", device) or
                not BLENDER_VERSION.fullmatch(version)
                or backend not in BLENDER_BACKENDS
                or os_name not in {"Windows", "Linux", "macOS"}):
            raise ValueError("Select an exact Blender device, version, backend and OS")
        return f"{BLENDER}/benchmarks/query/?" + urlencode({
            "device_name": device, "blender_version": version, "compute_type": backend,
            "operating_system": os_name, "group_by": "device_name", "response_type": "datatables",
        })

    @classmethod
    def capture_summary(cls, key, *, get=_benchmark_fetch):
        table = _object(json.loads(get(cls.summary_url(key))))
        snapshot = Snapshot(key, f"sha256:{_digest(table)}", _now(), table)
        cls.normalize_summary(snapshot)
        return snapshot

    @classmethod
    def normalize_summary(cls, snapshot):
        _timestamp(snapshot.retrieved_at, "benchmark retrieval timestamp")
        url = cls.summary_url(snapshot.key)
        device, version, backend, os_name = snapshot.key.split("|")
        table = _object(snapshot.payload)
        rows = table.get("rows")
        if (not isinstance(rows, list) or len(rows) > 1 or
                snapshot.revision != f"sha256:{_digest(table)}"):
            raise ValueError("Expected a single exact-device Blender summary snapshot")
        columns = [_object(col).get("display_name") for col in table["columns"]]
        if columns != ["Device Name", "Median Score", "Number of Benchmarks"]:
            raise ValueError("Blender summary metrics do not match the reviewed format")
        if not rows:
            return []
        name, value, count = rows[0]
        if name != device or type(count) is not int or not 1 <= count <= MAX_OBSERVATIONS:
            raise ValueError("Blender device summary did not resolve to a small exact-name cohort")
        value = _positive(value)
        return [BenchmarkObservation(
            cls.policy.source_id, snapshot.key, snapshot.revision, snapshot.retrieved_at,
            "Blender Open Data Cycles", None, "suite_aggregate", None, "cohort_median", "median_suite_score",
            value, "samples/min", value, "Blender score", "higher", device,
            "cpu" if backend == "CPU" else _gpu_form(device), backend,
            {"application": "Blender", "version": version, "os": os_name}, {},
            {"sample_count": count, "scene_set": "unspecified"},
            FieldEvidence(url, "rows[0].Median Score", "component"),
            cls.policy.licence, cls.policy.attribution, cls.policy.policy_reference,
        )]


def _mobile_paths(key):
    parts = key.split(":")
    if len(parts) not in (3, 4):
        raise ValueError("Select one Mobile Inference system and task")
    submitter, system, task = parts[:3]
    submitter, system, task = (_key(part, r"[A-Za-z0-9][A-Za-z0-9_-]{0,79}") for part in (submitter, system, task))
    if task.removesuffix("_offline") not in MOBILE_TASKS:
        raise ValueError("Select a reviewed v4.0 image classification workload")
    base = f"closed/{submitter}"
    scenario = "Offline" if task.endswith("_offline") else "SingleStream"
    result_dir = f"{base}/results/{system}/{task}-performance"
    if len(parts) == 4:
        scenario = parts[3]
        if (submitter != "Qualcomm_Innovation_Center" or task.endswith("_offline")
                or scenario not in {"Offline", "SingleStream"}):
            raise ValueError("Unknown Mobile Inference submission layout")
        result_dir = f"{base}/results/{system}/{task}/{scenario}/log_performance"
    return submitter, system, task, scenario, f"{base}/systems/{system}.json", f"{result_dir}/mlperf_log_summary.txt"


def _summary_fields(summary):
    if not isinstance(summary, str) or not summary.startswith("="):
        raise ValueError("Expected a Mobile Inference LoadGen summary")
    fields = {}
    for line in summary.splitlines():
        key, sep, value = line.strip().partition(":")
        if sep:
            key, value = key.strip(), value.strip()
            if key in fields and key in {"Scenario", "Mode", "Result is", "90th percentile latency (ns)", "Samples per second"}:
                raise ValueError("Duplicate primary Mobile Inference field")
            fields[key] = value
    return fields


def _mobile_configuration(hardware, model, system_id):
    fields = _fields(hardware, ("SoC_ID", "Memory", "DRAM", "Storage_type_1", "Graphics", "Accelerator_type_1",
                               "Accelerator type", "manufacturer_model", "region_code", "ram_gb", "storage_gb"))
    memory = re.fullmatch(r"([1-9]\d*)\s*GB", _text(fields.get("Memory")) or "", re.IGNORECASE)
    if memory:
        capacity = int(memory[1])
        if fields.get("ram_gb", capacity) != capacity:
            raise ValueError("Mobile system reports contradictory memory capacities")
        fields["ram_gb"] = capacity
    return {**fields, "system_id": system_id, "device_model": model}


class MobileInferenceAdapter:
    policy = _policy("mlcommons-mobile-v4", "Apache-2.0", f"{MOBILE_REPO}/blob/{MOBILE_REVISION}/LICENSE.md",
                     "MLCommons Association and the named benchmark submitter",
                     "Include the Apache licence, retain applicable notices, and mark modified material. "
                     "Published result claims require the MLCommons reporting and trademark disclosures.")

    @classmethod
    def capture(cls, key, *, get=_mobile_fetch):
        _, _, _, _, system_path, summary_path = _mobile_paths(key)
        system = _object(json.loads(get(f"{MOBILE_RAW}/{system_path}")))
        summary = get(f"{MOBILE_RAW}/{summary_path}").decode("utf-8")
        snapshot = Snapshot(key, MOBILE_REVISION, _now(), {"system": system, "summary": summary})
        cls.normalize(snapshot)
        return snapshot

    @classmethod
    def normalize(cls, snapshot):
        _timestamp(snapshot.retrieved_at, "benchmark retrieval timestamp")
        if snapshot.revision != MOBILE_REVISION:
            raise ValueError("Select the reviewed Mobile Inference repository revision")
        submitter, system_id, task, expected_scenario, system_path, summary_path = _mobile_paths(snapshot.key)
        data = _object(snapshot.payload)
        system = _object(data.get("system"))
        hardware, notes, software = (_object(system.get(name)) for name in ("system", "notes", "software"))
        fields = _summary_fields(data.get("summary"))
        scenario = fields.get("Scenario")
        if scenario != expected_scenario or fields.get("Mode") != "PerformanceOnly" or fields.get("Result is") != "VALID":
            raise ValueError("Mobile result must be valid and use the scenario implied by its source path")
        if scenario == "SingleStream":
            label, metric, raw_unit, unit, divisor, direction = (
                "90th percentile latency (ns)", "p90_latency", "ns", "ms", 1_000_000, "lower",
            )
        else:
            label, metric, raw_unit, unit, divisor, direction = (
                "Samples per second", "throughput", "samples/s", "samples/s", 1, "higher",
            )
        value = _positive(float(_required(fields.get(label))))
        model = _text(notes.get("Phone summary"))
        if model is None and submitter == "Samsung":
            model = _text(notes.get("SoC Product information"))
        configuration = _mobile_configuration(hardware, model, system_id)
        base = f"{MOBILE_REPO}/blob/{snapshot.revision}"
        workload, model_version = MOBILE_TASKS[task.removesuffix("_offline")]
        return [BenchmarkObservation(
            cls.policy.source_id, snapshot.key, snapshot.revision, snapshot.retrieved_at,
            "MLPerf® Mobile Inference", "4.0", workload, model_version, scenario,
            metric, value / divisor, unit, value, raw_unit, direction,
            _required(hardware.get("Processor_name") or hardware.get("Processor Name")), "mobile_device",
            _text(software.get("Vendor SDK")), software, configuration,
            {**_fields(fields, (*MOBILE_RUN_CONDITIONS, "performance_sample_count")),
             "division": "closed", "submitter": submitter, "loadgen_validity": "VALID", "submitted_task": task,
             "official_result_id": None},
            FieldEvidence(f"{base}/{summary_path}", label, "configuration"),
            cls.policy.licence, f"{cls.policy.attribution} ({submitter})", cls.policy.policy_reference,
            (f"{base}/{system_path}", MOBILE_REPORTING),
        )]
