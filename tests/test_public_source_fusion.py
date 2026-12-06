"""Offline adapter, transport, and fusion regression tests."""

import io
import json
from dataclasses import asdict, replace
from email.message import Message
from unittest import TestCase
from unittest.mock import MagicMock, Mock
from urllib.error import HTTPError, URLError

from backend.normalization.fusion import fuse
from backend.normalization.ingestion import _display_blocker
from backend.normalization.public_sources import (
    GPU_REVISION, GpuSpecsAdapter, LineageOSAdapter, RetrievalError, Snapshot,
    TechApiAdapter, WikidataAdapter, _PublicRedirectHandler, fetch,
)
from test_ingestion_step6c import Adapter, LAPTOP, OEM, RETRIEVED, record
from test_ingestion_step6e import phone_configuration


REV = "a" * 40
URL = "https://www.wikidata.org/wiki/Special:EntityData/Q456.json"
YAML = """type: phone
vendor: Fixture
name: Fixture Phone
codename: handset
models: [FIX-PH-IN, FIX-PH-US]
soc: Fixture chipset
ram: 8 GB LPDDR5X
storage: 256/512/1 TB UFS 4.0
screen: {resolution: 1080x2400, size: 6.2, technology: OLED, refresh_rate: 120}
battery: {capacity: 5000, tech: Li-Ion}
cameras: [{info: 12 MP telephoto}]
"""


def statement(value, **details):
    return {"mainsnak": {"datavalue": {"value": value}}, "id": "Q456$statement", "rank": "normal", **details}


def wiki_snapshot():
    return Snapshot("Q456", "44", RETRIEVED, {
        "entity": {"id": "Q456", "lastrevid": 44, "labels": {"mul": {"value": "Fixture Phone"}},
                   "claims": {"P31": [statement({"id": "Q19723451"})],
                              "P176": [statement({"id": "Q234"})], "P1716": [statement({"id": "Q123"})],
                              "P13525": [statement({"amount": "+8", "unit": "http://www.wikidata.org/entity/Q79765"},
                                                   references=[{"hash": "declared"}])],
                              "P2928": [statement({"amount": "+256", "unit": "http://www.wikidata.org/entity/Q79738"},
                                                  qualifiers={"P1001": [{"datavalue": {"value": {"id": "Q668"}}}]})]}},
        "related_labels": {"Q123": "Fixture", "Q234": "Contract Manufacturer"},
    })


def gpu_snapshot(segment="geforce-laptop"):
    def cite(value, **details):
        return {"value": value, "source": "gpu-vendor", **details}

    return Snapshot("rtx-5050-laptop-8gb", GPU_REVISION, RETRIEVED, {
        "gpu": {
            "id": "rtx-5050-laptop-8gb", "vendor": "NVIDIA", "name": cite("GeForce RTX 5050 Laptop GPU"),
            "segment": segment, "formFactor": cite("Laptop GPU" if segment == "geforce-laptop" else "Desktop GPU"),
            "architecture": cite("Blackwell"), "memory": {"capacity": cite(8), "type": cite("GDDR7"), "bandwidth": cite(384)},
            "maxPowerW": cite(100, quote="GPU subsystem power | 35 - 100 W"),
        },
        "sources": [{"id": "gpu-vendor", "url": "https://example.test/gpu"}],
    })


def cached(source, snapshot):
    return {"source": source, **asdict(snapshot)}


class AdapterTests(TestCase):
    def test_lineage_options_remain_family_evidence_and_media_is_excluded(self):
        getter = Mock(return_value=(YAML + "image: copyrighted.png\n").encode())
        snapshot = LineageOSAdapter.capture("handset", REV, get=getter)
        row, = LineageOSAdapter([snapshot]).records()
        self.assertEqual(row.fields["ram_gb"], 8)
        self.assertEqual(row.fields["battery_mah"], 5000)
        self.assertEqual(row.fields["camera_label"], "12 MP telephoto")
        self.assertTrue(row.fields["has_telephoto"])
        self.assertTrue({"storage_gb", "mpn", "region_code"}.isdisjoint(row.fields))
        meta = row.fields["source_metadata"]
        self.assertEqual(meta["model_ids"], ["FIX-PH-IN", "FIX-PH-US"])
        self.assertEqual(meta["configuration_options"]["storage_gb"], [])
        self.assertIn("256/512/1 TB", meta["configuration_labels"]["storage"])
        self.assertNotIn("image", snapshot.payload)
        self.assertIn(REV, row.source_url)
        self.assertEqual(row.evidence["battery_mah"].scope, "family")

    def test_malformed_and_missing_source_fields(self):
        for adapter, key, revision, invalid in (
            (LineageOSAdapter, "handset", REV, "broken: ["),
            (WikidataAdapter, "Q456", "44", "{"),
            (GpuSpecsAdapter, "rtx-5050-laptop-8gb", GPU_REVISION, "[false]"),
            (TechApiAdapter, "smartphone/fixture/2026/handset", REV, "broken"),
        ):
            with self.subTest(adapter=adapter), self.assertRaises(ValueError):
                adapter.normalize(Snapshot(key, revision, RETRIEVED, invalid))
        row = LineageOSAdapter.normalize(Snapshot("handset", REV, RETRIEVED, "type: phone\ncodename: handset\n"))
        self.assertEqual(set(row.fields), {"category", "source_metadata"})

    def test_wikidata_keeps_references_and_qualifiers_without_promoting_them(self):
        row = WikidataAdapter.normalize(wiki_snapshot())
        self.assertEqual((row.fields["brand"], row.fields["model"], row.fields["ram_gb"]), ("Fixture", "Fixture Phone", 8))
        self.assertNotIn("storage_gb", row.fields)
        meta = row.fields["source_metadata"]
        self.assertEqual(meta["entity_id"], "Q456")
        self.assertEqual(meta["relationships"]["manufacturer"][0]["id"], "Q234")
        self.assertEqual(meta["statements"]["ram_gb"][0]["references"][0]["hash"], "declared")
        self.assertIn("P1001", meta["statements"]["storage_gb"][0]["qualifiers"])
        self.assertEqual(row.evidence["model"].locator, "labels.mul")

    def test_wikidata_retrieval_pins_revisions_and_drops_media(self):
        entity = wiki_snapshot().payload["entity"]
        entity["claims"]["P18"] = [statement("Excluded image.jpg")]
        getter = Mock(return_value=json.dumps({"entities": {"Q456": entity}}).encode())
        snapshot = WikidataAdapter.capture("Q456", get=getter)
        getter.assert_called_once_with(URL)
        self.assertNotIn("P18", snapshot.payload["entity"]["claims"])

    def test_gpu_keeps_vendor_power_scope_and_citations(self):
        row = GpuSpecsAdapter.normalize(gpu_snapshot())
        self.assertEqual((row.fields["gpu_power_lower_w"], row.fields["gpu_power_upper_w"]), (35, 100))
        self.assertEqual(row.fields["gpu_bandwidth_gb_s"], 384)
        self.assertNotIn("laptop_tgp_w", row.fields)
        self.assertEqual(row.fields["source_metadata"]["power_scope"], "gpu_subsystem")
        self.assertEqual(row.evidence["gpu_bandwidth_gb_s"].source_url, "https://example.test/gpu")
        with self.assertRaises(ValueError):
            GpuSpecsAdapter.normalize(replace(gpu_snapshot(), revision="main"))

    def test_gpu_capture_extracts_only_the_selected_pinned_record(self):
        snapshot = gpu_snapshot()
        prefix = json.dumps({"sources": snapshot.payload["sources"]}, indent=2).encode()
        body = json.dumps({"gpus": [{"id": "ignored"}, snapshot.payload["gpu"]]}, indent=2).encode()
        getter = Mock(side_effect=[body, prefix])
        captured = GpuSpecsAdapter.capture(snapshot.key, (100, 900), (0, 99), get=getter)
        self.assertEqual(captured.payload, snapshot.payload)
        self.assertEqual([call.kwargs["byte_range"] for call in getter.call_args_list], [(100, 900), (0, 99)])

    def test_techapi_requires_clearance_and_excludes_phonedb(self):
        data = {"name": "Fixture Phone", "brand": "Fixture", "ram_gb": 8, "refresh_hz": 120,
                "source_urls": ["https://example.test/phone"], "msrp_usd": 9, "image": "private.png"}
        clearance = {"ram_gb": {"upstream_url": "https://example.test/phone", "path": "ram_gb",
                                "review_url": "https://example.test/terms", "rationale": "Checked factual use"}}
        getter = Mock(return_value=json.dumps(data).encode())
        key = "smartphone/fixture/2026/handset"
        row = TechApiAdapter.normalize(TechApiAdapter.capture(key, REV, cleared=clearance, get=getter))
        self.assertEqual(row.fields["ram_gb"], 8)
        self.assertTrue({"refresh_hz", "image", "price", "msrp_usd"}.isdisjoint(row.fields))
        data["source_urls"].append("https://phonedb.net/handset")
        getter.return_value = json.dumps(data).encode()
        row = TechApiAdapter.normalize(TechApiAdapter.capture(key, REV, cleared=clearance, get=getter))
        self.assertTrue(row.fields["source_metadata"]["excluded_unresolved_upstream"])
        self.assertTrue({"ram_gb", "model"}.isdisjoint(row.fields))

    def test_rate_limit_backoff_timeout_and_sanitized_failure(self):
        headers = Message()
        headers["Retry-After"] = "3"
        limited = HTTPError(URL, 429, "Rate limited", headers, io.BytesIO())
        manager = MagicMock()
        response = manager.__enter__.return_value
        response.geturl.return_value = URL
        response.read.return_value = b"{}"
        sleep = Mock()
        getter = Mock(side_effect=[limited, manager])
        self.assertEqual(fetch(URL, opener=getter, sleep=sleep), b"{}")
        sleep.assert_called_once_with(3.0)
        self.assertIn("TechWisee", getter.call_args.args[0].get_header("User-agent"))
        self.assertEqual(getter.call_args.kwargs["timeout"], 12)
        headers.replace_header("Retry-After", "30")
        getter = Mock(side_effect=HTTPError(URL, 429, "Rate limited", headers, io.BytesIO()))
        with self.assertRaisesRegex(RetrievalError, "HTTP 429"):
            fetch(URL, opener=getter, sleep=sleep)
        getter.assert_called_once()
        with self.assertRaisesRegex(RetrievalError, "^Public source request failed$"):
            fetch(URL, opener=Mock(side_effect=URLError("internal detail")))

    def test_redirect_rejects_outside_host_before_following(self):
        handler = _PublicRedirectHandler()
        with self.assertRaisesRegex(RetrievalError, "Unexpected public-source redirect"):
            handler.redirect_request(None, None, 302, "", {}, "https://example.test/redirect")

    def test_partial_gpu_response_is_required_before_read(self):
        manager = MagicMock()
        response = manager.__enter__.return_value
        response.status = 200
        response.geturl.return_value = "https://raw.githubusercontent.com/example/record.json"
        with self.assertRaisesRegex(RetrievalError, "did not honor"):
            fetch(response.geturl.return_value, byte_range=(3, 8), opener=Mock(return_value=manager))
        response.read.assert_not_called()


class FusionTests(TestCase):
    def test_failed_supplement_retains_other_candidates_and_an_explicit_blocker(self):
        cache = {"snapshots": [cached("wikidata", wiki_snapshot())],
                 "failures": [{"source": "lineageos", "key": "handset", "reason": "Public source HTTP 429"}]}
        plan = {"candidates": ["wikidata:Q456"], "family_links": [
            {"candidate": "wikidata:Q456", "record": "lineageos:handset",
             "rationale": "Checked family model", "evidence_url": "https://example.test/codename"}]}
        result = fuse([], cache, plan)
        self.assertEqual(len(result["candidates"]), 1)
        self.assertEqual(result["candidates"][0]["new_specification_fields"], [])
        self.assertEqual(result["unavailable_family_links"][0]["code"], "source_record_unavailable")

    def test_family_fusion_requires_independent_evidence_and_replays_deterministically(self):
        entries = [cached("wikidata", wiki_snapshot()),
                   cached("lineageos", Snapshot("handset", REV, RETRIEVED, YAML))]
        plan = {"candidates": ["wikidata:Q456"]}
        row, = fuse([], {"snapshots": entries}, plan)["candidates"]
        self.assertEqual(row["matches"][0]["classification"], "provisional")
        self.assertEqual(row["new_specification_fields"], [])
        plan["family_links"] = [{"candidate": "wikidata:Q456", "record": "lineageos:handset",
                                 "rationale": "Checked codename against manufacturer",
                                 "evidence_url": "https://example.test/codename"}]
        first = fuse([], {"snapshots": entries}, plan)
        self.assertEqual(first, fuse([], {"snapshots": list(reversed(entries))}, plan))
        row, = first["candidates"]
        self.assertIn("refresh_hz", row["new_specification_fields_by_source"]["lineageos"])
        self.assertEqual(row["family_reference"]["identity"]["brand"], "Fixture")
        self.assertEqual(row["family_reference"]["fields"]["battery_mah"], 5000)
        self.assertNotIn("storage_gb", row["family_reference"]["fields"])
        self.assertEqual(row["family_reference"]["field_provenance"]["refresh_hz"][0]["licence"], "CC-BY-SA-3.0")
        self.assertEqual(row["consolidated"]["configuration_identity"]["status"], "unresolved")
        self.assertFalse(row["consolidated"]["publication"]["eligible"])

    def test_incompatible_regional_configurations_stay_separate(self):
        a = phone_configuration("anchor")
        b = phone_configuration("foreign", storage=512)
        b = replace(b, fields={**b.fields, "region_code": "US"})
        plan = {"candidates": [f"{OEM.source_id}:anchor", f"{OEM.source_id}:foreign"]}
        row, other = fuse([Adapter(OEM, [a, b])], {"snapshots": []}, plan)["candidates"]
        self.assertEqual(row["matches"][0]["classification"], "incompatible_configuration")
        self.assertEqual(row["consolidated"]["objective_specs"]["storage_gb"], 256)
        self.assertEqual(other["consolidated"]["objective_specs"]["storage_gb"], 512)

    def test_same_configuration_can_enrich_with_a_checked_field(self):
        a = phone_configuration("anchor")
        b = replace(a, external_record_key="other", fields={**a.fields, "weight_g": 183},
                    evidence={**a.evidence, "weight_g": a.evidence["ram_gb"]})
        plan = {"candidates": [f"{OEM.source_id}:anchor", f"{OEM.source_id}:other"]}
        row, _ = fuse([Adapter(OEM, [a, b])], {"snapshots": []}, plan)["candidates"]
        self.assertEqual(row["matches"][0]["classification"], "verified_configuration")
        self.assertEqual(row["consolidated"]["objective_specs"]["weight_g"], 183)

    def test_same_retail_identifier_retains_conflicting_observations(self):
        a = record("anchor", LAPTOP, exact=True)
        b = record("other", {**LAPTOP, "ram_gb": 32}, exact=True)
        plan = {"candidates": [f"{OEM.source_id}:anchor", f"{OEM.source_id}:other"]}
        row, _ = fuse([Adapter(OEM, [a, b])], {"snapshots": []}, plan)["candidates"]
        grouped = row["consolidated"]
        self.assertEqual(row["matches"][0]["classification"], "conflicting")
        self.assertIsNone(grouped["objective_specs"]["ram_gb"])
        self.assertEqual(grouped["configuration_identity"]["status"], "conflicting")
        self.assertEqual(len(grouped["field_provenance"]["ram_gb"]), 2)
        self.assertFalse(any(item["selected"] for item in grouped["field_provenance"]["ram_gb"]))

    def test_component_enrichment_requires_the_correct_form_and_preserves_laptop_specs(self):
        laptop = record("anchor", {**LAPTOP, "gpu": "NVIDIA GeForce RTX 5050 8 GB GDDR7"}, exact=True)
        plan = {"candidates": [f"{OEM.source_id}:anchor"]}
        result, = fuse([Adapter(OEM, [laptop])], {"snapshots": [cached("gpu-specs", gpu_snapshot())]}, plan)["candidates"]
        component = result["component_reference"]
        self.assertEqual(component["fields"]["gpu_bandwidth_gb_s"], 384)
        self.assertEqual(component["field_provenance"]["gpu_power_upper_w"][0]["scope"], "component")
        self.assertNotIn("gpu_power_upper_w", result["consolidated"]["objective_specs"])
        self.assertEqual(result["consolidated"]["retail_identity_status"], "verified_exact_variant")
        cache = {"snapshots": [cached("gpu-specs", gpu_snapshot("geforce-desktop"))]}
        result, = fuse([Adapter(OEM, [laptop])], cache, plan)["candidates"]
        self.assertEqual(result["component_reference"]["fields"], {})

    def test_share_alike_version_and_upstream_permissions_are_independent(self):
        self.assertEqual(_display_blocker(LineageOSAdapter.policy, None), "share_alike_output_licence_required")
        self.assertIsNone(_display_blocker(LineageOSAdapter.policy, "CC-BY-SA-3.0"))
        self.assertEqual(_display_blocker(TechApiAdapter.policy, "CC-BY-SA-4.0"), "publication_rights_not_cleared")
