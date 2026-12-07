"""Offline regression fixtures for bounded public benchmark evidence."""

import json
from dataclasses import asdict, replace
from unittest import TestCase
from unittest.mock import Mock

from backend.normalization.benchmark_review import capture_benchmarks, comparable, match_observation, replay_benchmarks
from backend.normalization.benchmark_sources import (
    MOBILE_REVISION, BlenderOpenDataAdapter, MobileInferenceAdapter,
)
from backend.normalization.public_sources import _PublicRedirectHandler, RetrievalError


UUID = "d36209df-3058-4627-aeac-dcb09f856ebe"


def scope(value):
    return {"selected": True, "scope": "exact_variant", "normalized_value": value,
            "configuration_evidence": True, "bound_to_configuration": True}


def candidate(category="laptops"):
    specs = ({"gpu": "NVIDIA GeForce RTX 5050 8 GB GDDR7", "gpu_power_limit_w": 85, "gpu_power_profile": "max"}
             if category == "laptops" else {"ram_gb": 8, "storage_gb": 256, "processor": "Fixture SoC"})
    identity_fields = {"manufacturer_model": "TEST-IN-01", "region_code": "IN"}
    return {
        "consolidated": {
            "identity": {"category": category, "brand": "Fixture", "model": "Phone Test", "region_code": "IN"},
            "configuration_identity": {"status": "verified_configuration", "manufacturer_model": "TEST-IN-01"},
            "objective_specs": specs,
            "field_provenance": {name: [scope(value)] for name, value in (specs | identity_fields).items()},
        },
        "component_reference": {
            "fields": {"form_factor": "Laptop GPU"},
            "field_provenance": {"form_factor": [
                {"selected": True, "scope": "component", "normalized_value": "Laptop GPU"},
            ]},
        },
    }


def blender_snapshot(*, stats=None, device="NVIDIA GeForce RTX 5050 Laptop GPU", power=85,
                     backend="OPTIX", version="4.3.0"):
    row = {
        "scene": {"label": "classroom", "checksum": "fixture-scene-checksum"},
        "stats": {"time_limit": 30, **({"samples_per_minute": 42} if stats is None else stats)},
        "device_info": {"device_type": backend, "compute_devices": [{"name": device, "type": backend}],
                        "gpu_power_limit_w": power, "gpu_power_profile": "max"},
        "system_info": {"system": "Fixture OS"},
        "blender_version": {"version": version, "build_hash": "fixture-build"},
        "benchmark_script": {"label": "3.1.2", "checksum": "fixture-script-checksum"},
    }
    page = '<script id="raw-benchmark-data" type="application/json">' + json.dumps([row]) + "</script>"
    return BlenderOpenDataAdapter.capture(UUID, get=Mock(return_value=page.encode()))


def mobile_snapshot(*, primary="90th percentile latency (ns) : 2000000", task="image_classification_v2",
                    scenario="SingleStream", status="VALID"):
    system = {
        "system": {"Processor_name": "Fixture SoC", "manufacturer_model": "TEST-IN-01",
                   "region_code": "IN", "ram_gb": 8, "storage_gb": 256},
        "notes": {"Phone summary": "Fixture Phone Test"},
        "software": {"Vendor SDK": "Fixture SDK v1", "Android_version": "Fixture Android"},
    }
    summary = (f"====\nScenario : {scenario}\nMode : PerformanceOnly\n{primary}\nResult is : {status}\n"
               "samples_per_query : 1\ntarget_qps : 1000\nmin_duration (ms) : 60000\nmin_query_count : 1024\n")
    return MobileInferenceAdapter.capture(f"Samsung:fixture:{task}",
                                          get=Mock(side_effect=[json.dumps(system).encode(), summary.encode()]))


class BenchmarkAdapterTests(TestCase):
    def test_blender_single_submission_keeps_scene_and_sources(self):
        snapshot = blender_snapshot()
        row, = BlenderOpenDataAdapter.normalize(snapshot)
        self.assertEqual((row.workload, row.version, row.software["version"]), ("classroom", "3.1.2", "4.3.0"))
        self.assertEqual((row.value, row.unit, row.direction, row.evidence.scope), (42, "samples/min", "higher", "component"))
        self.assertEqual(row.licence, "CC0-1.0")
        self.assertIn(UUID, row.evidence.source_url)
        self.assertIn("Blender Foundation", row.attribution)
        with self.assertRaisesRegex(ValueError, "revision"):
            BlenderOpenDataAdapter.normalize(replace(snapshot, revision="different"))

    def test_blender_summary_preserves_observational_scope_and_count(self):
        device = "NVIDIA GeForce RTX 5050 Laptop GPU"
        key = f"{device}|4.3.0|OPTIX|Windows"
        table = {"columns": [{"display_name": name} for name in ("Device Name", "Median Score", "Number of Benchmarks")],
                 "rows": [[device, 42, 2]]}
        snap = BlenderOpenDataAdapter.capture_summary(key, get=Mock(return_value=json.dumps(table).encode()))
        row, = BlenderOpenDataAdapter.normalize_summary(snap)
        self.assertEqual((row.workload, row.scenario, row.conditions["sample_count"]), ("suite_aggregate", "cohort_median", 2))
        self.assertFalse(comparable(row, row))
        table["rows"].append(["NVIDIA GeForce RTX 5050", 42, 1])
        with self.assertRaisesRegex(ValueError, "single exact-device"):
            BlenderOpenDataAdapter.capture_summary(key, get=Mock(return_value=json.dumps(table).encode()))

    def test_blender_rejects_unreviewed_backend_and_unversioned_build(self):
        with self.assertRaisesRegex(ValueError, "backend"):
            blender_snapshot(backend="unspecified")
        with self.assertRaisesRegex(ValueError, "versions"):
            blender_snapshot(version="latest")

    def test_invalid_missing_and_nonpositive_measurements_are_rejected(self):
        for value in (None, -2, 0, True, "42", float("nan"), float("inf")):
            with self.subTest(value=value), self.assertRaises(ValueError):
                blender_snapshot(stats={"samples_per_minute": value})
        for primary, status in (("", "VALID"), ("90th percentile latency (ns) : -2", "VALID"),
                                ("90th percentile latency (ns) : nan", "VALID"),
                                ("90th percentile latency (ns) : 2", "INVALID")):
            with self.subTest(primary=primary, status=status), self.assertRaises(ValueError):
                mobile_snapshot(primary=primary, status=status)

    def test_mobile_normalizes_units_without_reinterpreting_scenarios(self):
        single, = MobileInferenceAdapter.normalize(mobile_snapshot())
        offline, = MobileInferenceAdapter.normalize(mobile_snapshot(primary="Samples per second : 42",
                                                                     task="image_classification_offline", scenario="Offline"))
        self.assertEqual((single.raw_value, single.raw_unit, single.value, single.unit), (2_000_000, "ns", 2, "ms"))
        self.assertEqual((offline.value, offline.unit, offline.direction), (42, "samples/s", "higher"))
        self.assertEqual(single.direction, "lower")
        self.assertEqual(single.workload_revision, "MobileNetV4-Conv-L")
        self.assertEqual(offline.workload_revision, "MobileNetEdgeTPU")
        self.assertFalse(comparable(single, offline))
        with self.assertRaisesRegex(ValueError, "scenario"):
            mobile_snapshot(primary="Samples per second : 42", scenario="Offline")

    def test_mobile_rejects_an_unreviewed_workload_before_requests(self):
        fetch = Mock()
        with self.assertRaisesRegex(ValueError, "reviewed v4.0"):
            MobileInferenceAdapter.capture("Samsung:fixture:unspecified_task", get=fetch)
        fetch.assert_not_called()

    def test_mobile_retains_pinned_source_policy_and_conditions(self):
        row, = MobileInferenceAdapter.normalize(mobile_snapshot())
        self.assertEqual((row.licence, row.source_revision, row.evidence.scope), ("Apache-2.0", MOBILE_REVISION, "configuration"))
        self.assertEqual(row.conditions["loadgen_validity"], "VALID")
        self.assertIn(MOBILE_REVISION, row.evidence.source_url)
        self.assertIn("Samsung", row.attribution)
        self.assertTrue(row.related_sources[0].endswith("/systems/fixture.json"))
        self.assertIsNone(row.conditions["official_result_id"])
        self.assertFalse(MobileInferenceAdapter.policy.permits("public_display"))

    def test_caps_are_checked_before_capture_and_replay_is_deterministic(self):
        requests = [{"adapter": "blender_submission", "key": str(index)} for index in range(11)]
        with self.assertRaisesRegex(ValueError, "observation limit"):
            capture_benchmarks(requests)
        snapshots = [{"adapter": "blender_submission", **asdict(blender_snapshot())},
                     {"adapter": "mobile_summary", **asdict(mobile_snapshot())}]
        self.assertEqual(replay_benchmarks({"snapshots": snapshots}),
                         replay_benchmarks({"snapshots": snapshots[::-1]}))
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            replay_benchmarks({"snapshots": [snapshots[0], snapshots[0]]})

    def test_blender_transport_rejects_cross_host_redirects(self):
        redirects = _PublicRedirectHandler({"opendata.blender.org"})
        with self.assertRaisesRegex(RetrievalError, "redirect"):
            redirects.redirect_request(None, None, 302, "", {}, "https://raw.githubusercontent.com/other/document")


class BenchmarkMatchingTests(TestCase):
    def test_blender_requires_comparable_versions_workloads_and_backends(self):
        row, = BlenderOpenDataAdapter.normalize(blender_snapshot())
        self.assertTrue(comparable(row, row))
        for changes in ({"version": "4.0"}, {"workload": "monster"}, {"backend": "CUDA"},
                        {"software": {**row.software, "version": "5.0.0"}}, {"workload_revision": None}):
            with self.subTest(changes=changes):
                self.assertFalse(comparable(row, replace(row, **changes)))

    def test_desktop_and_laptop_gpu_are_distinct(self):
        row, = BlenderOpenDataAdapter.normalize(blender_snapshot(device="NVIDIA GeForce RTX 5050"))
        self.assertEqual(match_observation(row, candidate()),
                         ("rejected", "desktop_gpu_is_a_different_component"))

    def test_laptop_gpu_power_requires_matching_configuration_evidence(self):
        matching, = BlenderOpenDataAdapter.normalize(blender_snapshot())
        unknown, = BlenderOpenDataAdapter.normalize(blender_snapshot(power=None))
        different, = BlenderOpenDataAdapter.normalize(blender_snapshot(power=50))
        self.assertEqual(match_observation(matching, candidate())[0], "matched_component")
        self.assertEqual(match_observation(unknown, candidate())[0], "ambiguous")
        self.assertEqual(match_observation(different, candidate())[0], "rejected")
        self.assertFalse(comparable(matching, unknown))
        self.assertFalse(comparable(matching, different))
        row = candidate()
        row["consolidated"]["field_provenance"]["gpu_power_limit_w"][0]["scope"] = "component"
        self.assertEqual(match_observation(matching, row)[0], "ambiguous")

    def test_mobile_exact_device_scope_and_missing_configuration(self):
        row, = MobileInferenceAdapter.normalize(mobile_snapshot())
        self.assertEqual(match_observation(row, candidate("smartphones"))[0], "matched_configuration")
        self.assertEqual(match_observation(row, candidate())[0], "not_applicable")
        unverified = replace(row, configuration={**row.configuration, "manufacturer_model": None})
        self.assertEqual(match_observation(unverified, candidate("smartphones"))[0], "ambiguous")
        different_device = replace(row, configuration={**row.configuration, "device_model": "Other Phone"})
        self.assertEqual(match_observation(different_device, candidate("smartphones"))[0], "rejected")
        different_soc = replace(row, hardware="Other SoC")
        self.assertEqual(match_observation(different_soc, candidate("smartphones"))[0], "rejected")
        family_only = replace(row, evidence=replace(row.evidence, scope="family"))
        self.assertEqual(match_observation(family_only, candidate("smartphones"))[0], "rejected")
        unbound = candidate("smartphones")
        unbound["consolidated"]["field_provenance"]["region_code"][0]["bound_to_configuration"] = False
        self.assertEqual(match_observation(row, unbound)[0], "ambiguous")

    def test_mobile_comparison_requires_workload_version_backend_and_run_conditions(self):
        row, = MobileInferenceAdapter.normalize(mobile_snapshot())
        self.assertTrue(comparable(row, row))
        for changes in ({"version": "4.1"}, {"workload_revision": "MobileNetEdgeTPU"}, {"backend": "Other SDK"},
                        {"conditions": {**row.conditions, "min_duration (ms)": "120000"}}, {"conditions": {}}):
            with self.subTest(changes=changes):
                self.assertFalse(comparable(row, replace(row, **changes)))
