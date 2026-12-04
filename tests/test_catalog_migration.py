import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import app
from backend.categories.registry import CATEGORIES
from backend.data.catalog import (
    CANONICAL_PRODUCTS,
    CATALOG_MIGRATION_AUDIT,
    PRODUCTS,
    get_canonical_product_by_id,
    get_product_by_id,
)
from backend.data.catalog_migration import (
    AC_SPEAKER_SENTINEL_IDS,
    LEGACY_BINARY_STORAGE_TB_IDS,
    WIRED_HEADPHONE_SENTINEL_IDS,
    build_evaluation_payload,
    migrate_legacy_product,
    revert_to_legacy_record,
)
from backend.data.compat import extract_recommender_feature_row
from backend.data.price_history import QUARANTINED_PRICE_HISTORY
from backend.data.price_radar import QUARANTINED_PRICE_RADAR
from backend.engine.comparator import compare_products
from backend.engine.price_radar import get_price_radar_for_product
from backend.engine.recommender import recommend_products
from backend.engine.search import search_catalog


class CatalogMigrationTests(unittest.TestCase):
    def test_126_product_ids_and_category_counts_preserved(self):
        expected_counts = {
            "laptops": 12,
            "smartphones": 12,
            "televisions": 10,
            "monitors": 10,
            "cameras": 10,
            "headphones": 12,
            "microphones": 10,
            "keyboards": 10,
            "mice": 10,
            "speakers": 10,
            "tablets": 10,
            "gaming": 10,
        }
        self.assertEqual(len(CANONICAL_PRODUCTS), 126)
        self.assertEqual(len(PRODUCTS), 126)
        self.assertEqual(
            [c["id"] for c in CANONICAL_PRODUCTS],
            [p["id"] for p in PRODUCTS],
        )
        self.assertEqual(len({p["id"] for p in PRODUCTS}), 126)

        actual_counts = {
            cat: sum(1 for p in CANONICAL_PRODUCTS if p["category"] == cat)
            for cat in CATEGORIES
        }
        self.assertEqual(actual_counts, expected_counts)
        self.assertEqual(CATALOG_MIGRATION_AUDIT["counts"]["category_counts_after"], expected_counts)

    def test_editorial_scores_separated_with_honest_provenance(self):
        total_slots = 0
        present_slots = 0
        na_slots = 0

        for canon in CANONICAL_PRODUCTS:
            obj = canon["objective_specs"]
            self.assertFalse(
                any(k.endswith("_score") for k in obj),
                f"{canon['id']} still has *_score inside objective_specs",
            )
            evals = canon["evaluations"]
            self.assertEqual(evals["scoring_version"], "legacy_demo_v1")
            self.assertEqual(evals["evaluation_origin"], "demo_editorial")
            self.assertEqual(evals["verification_status"], "unverified")
            self.assertFalse(evals["is_independent_benchmark"])
            self.assertIsNone(evals["evaluated_at"])

            for mname, mdata in evals["metrics"].items():
                total_slots += 1
                self.assertEqual(mdata["evaluation_origin"], "demo_editorial")
                self.assertEqual(mdata["verification_status"], "unverified")
                self.assertEqual(mdata["scale"], "/10")
                self.assertEqual(mdata["scale_max"], 10.0)
                self.assertIsNone(mdata["evaluated_at"])
                if mdata["status"] == "present":
                    present_slots += 1
                    self.assertIsInstance(mdata["value"], float)
                    self.assertGreaterEqual(mdata["value"], 1.0)
                    self.assertLessEqual(mdata["value"], 10.0)
                elif mdata["status"] == "not_applicable":
                    na_slots += 1
                    self.assertIsNone(mdata["value"])
                else:
                    self.fail(f"Unexpected evaluation status on {canon['id']}.{mname}: {mdata['status']}")

        self.assertEqual(total_slots, 444)
        self.assertEqual(present_slots, 441)
        self.assertEqual(na_slots, 3)

        # Scale metadata must not force "0-10" when a custom metric scale is specified
        custom_eval = build_evaluation_payload(
            "monitors",
            {"sharpness_score": 88.0, "ergonomics_score": 8.5},
            scale_map={"sharpness_score": "0-100"},
        )
        self.assertEqual(custom_eval["metrics"]["sharpness_score"]["scale"], "0-100")
        self.assertIsNone(custom_eval["metrics"]["sharpness_score"]["scale_max"])
        self.assertEqual(custom_eval["metrics"]["ergonomics_score"]["scale"], "/10")
        self.assertEqual(custom_eval["metrics"]["ergonomics_score"]["scale_max"], 10.0)

    def test_missing_evaluation_score_stays_null_never_zero(self):
        ev = build_evaluation_payload(
            "headphones",
            {"sound_score": 8.5, "anc_score": None, "mic_score": None, "comfort_score": 8.0},
            not_applicable_scores=("mic_score",),
        )
        self.assertIsNone(ev["scores"]["anc_score"])
        self.assertEqual(ev["metrics"]["anc_score"]["status"], "missing")
        self.assertIsNone(ev["metrics"]["anc_score"]["value"])
        self.assertIsNone(ev["scores"]["mic_score"])
        self.assertEqual(ev["metrics"]["mic_score"]["status"], "not_applicable")

    def test_sentinels_replaced_by_capabilities_and_genuine_zeros_preserved(self):
        # 3 wired-only passive headphones: no battery=99 and no mic_score=0.0 anywhere
        for pid in WIRED_HEADPHONE_SENTINEL_IDS:
            canon = get_canonical_product_by_id(pid)
            ser = get_product_by_id(pid)
            assert canon and ser
            self.assertFalse(canon["capabilities"]["is_battery_powered"])
            self.assertFalse(canon["capabilities"]["has_microphone"])
            self.assertEqual(canon["capabilities"]["power_source"], "passive_wired")
            self.assertIsNone(canon["objective_specs"]["battery_hours"])
            self.assertEqual(canon["spec_field_states"]["battery_hours"], "not_applicable")
            self.assertIsNone(canon["evaluations"]["scores"]["mic_score"])
            self.assertEqual(canon["evaluations"]["metrics"]["mic_score"]["status"], "not_applicable")
            self.assertIsNone(ser["specs"]["battery_hours"])
            self.assertIsNone(ser["specs"]["mic_score"])
            self.assertEqual(len(canon["migration_meta"]["removed_sentinels"]), 2)

        # 7 AC-powered stationary speakers: no battery_hours=0 anywhere
        for pid in AC_SPEAKER_SENTINEL_IDS:
            canon = get_canonical_product_by_id(pid)
            ser = get_product_by_id(pid)
            assert canon and ser
            self.assertFalse(canon["capabilities"]["is_battery_powered"])
            self.assertEqual(canon["capabilities"]["power_source"], "ac_mains")
            self.assertIsNone(canon["objective_specs"]["battery_hours"])
            self.assertEqual(canon["spec_field_states"]["battery_hours"], "not_applicable")
            self.assertIsNone(ser["specs"]["battery_hours"])

        # Portable speakers retain battery hours and capability
        jbl = get_canonical_product_by_id("spk-jbl-charge5")
        assert jbl
        self.assertTrue(jbl["capabilities"]["is_battery_powered"])
        self.assertEqual(jbl["objective_specs"]["battery_hours"], 20)
        self.assertEqual(jbl["spec_field_states"]["battery_hours"], "present")

        # Genuine zeros MUST stay present as real numeric zeros (not treated as sentinels)
        genuine_zeros = [
            ("tv-tcl-q6-55", "hdmi_21_ports", 0),
            ("mon-lg-27gp850", "usbc_pd_watts", 0),
            ("mon-asus-pg27aqdm", "usbc_pd_watts", 0),
            ("mon-dell-aw3423dwf", "usbc_pd_watts", 0),
            ("mon-dell-p2425h", "usbc_pd_watts", 0),
            ("mon-samsung-odyssey-g8", "usbc_pd_watts", 0),
            ("cam-sony-zve10ii", "ibis_stops", 0.0),
            ("cam-canon-r8", "ibis_stops", 0.0),
            ("cam-canon-r50", "ibis_stops", 0.0),
        ]
        for pid, field, val in genuine_zeros:
            canon = get_canonical_product_by_id(pid)
            ser = get_product_by_id(pid)
            assert canon and ser
            self.assertEqual(canon["objective_specs"][field], val)
            self.assertEqual(canon["spec_field_states"][field], "present")
            self.assertEqual(ser["specs"][field], val)

        # Genuine 99 values (DCI-P3 % on monitors, weight_g on mice) stay intact
        self.assertEqual(get_canonical_product_by_id("mon-apple-studio")["objective_specs"]["color_gamut_pct"], 99)
        self.assertEqual(get_canonical_product_by_id("mse-logi-g305")["objective_specs"]["weight_g"], 99)

    def test_optional_battery_wh_storage_ambiguity_and_quarantines_preserved(self):
        for lap in [c for c in CANONICAL_PRODUCTS if c["category"] == "laptops"]:
            self.assertIsNone(lap["objective_specs"]["battery_wh"])
            self.assertEqual(lap["spec_field_states"]["battery_wh"], "missing")
            self.assertIn("optional_battery_wh_unreported", lap["migration_meta"]["ambiguities"])

        for pid in LEGACY_BINARY_STORAGE_TB_IDS:
            canon = get_canonical_product_by_id(pid)
            assert canon
            self.assertEqual(canon["objective_specs"]["storage_gb"], 1024)
            self.assertIn(
                "storage_gb=1024_legacy_binary_convention_vs_step2a_decimal_1000gb",
                canon["migration_meta"]["ambiguities"],
            )

        # Baseline categories do not claim full normalization or verification
        for canon in CANONICAL_PRODUCTS:
            self.assertFalse(canon["migration_meta"]["is_fully_normalized"])
            self.assertFalse(canon["migration_meta"]["is_factually_verified"])
            self.assertEqual(canon["trust"]["data_origin"], "demo")
            self.assertEqual(canon["trust"]["spec_verification"], "unverified")

        # Existing Step 1 quarantines remain enforced
        self.assertIn("lap-zenbook-14", QUARANTINED_PRICE_RADAR)
        self.assertIn("lap-pavilion-aero", QUARANTINED_PRICE_RADAR)
        self.assertIn("lap-zenbook-14", QUARANTINED_PRICE_HISTORY)
        radar = get_price_radar_for_product(get_product_by_id("lap-zenbook-14"))
        self.assertFalse(radar["has_radar_data"])
        self.assertTrue(radar["is_quarantined"])

    def test_migration_determinism_idempotency_and_reversibility(self):
        for canon in CANONICAL_PRODUCTS:
            reverted = revert_to_legacy_record(canon)
            remigrated_1 = migrate_legacy_product(reverted)
            remigrated_2 = migrate_legacy_product(reverted)
            self.assertEqual(remigrated_1, remigrated_2)
            # Re-migrated structure preserves objective specs, states, evaluations, and sentinels identically
            self.assertEqual(remigrated_1["objective_specs"], canon["objective_specs"])
            self.assertEqual(remigrated_1["evaluations"], canon["evaluations"])
            self.assertEqual(remigrated_1["capabilities"], canon["capabilities"])
            self.assertEqual(
                remigrated_1["migration_meta"]["removed_sentinels"],
                canon["migration_meta"]["removed_sentinels"],
            )

        self.assertEqual(CATALOG_MIGRATION_AUDIT["sentinels_removed"]["total_removed"], 13)
        self.assertEqual(CATALOG_MIGRATION_AUDIT["sentinels_removed"]["records_affected"], 10)
        self.assertEqual(CATALOG_MIGRATION_AUDIT["sentinels_removed"]["sentinel_leaks_in_serialized_api"], 0)

    def test_compatibility_adapter_prevents_mutation_of_canonical_records(self):
        orig_canon = get_canonical_product_by_id("hp-ath-m50x")
        ser = get_product_by_id("hp-ath-m50x")
        assert orig_canon and ser

        # Mutate every nested container on serialized object + returned canonical copy
        ser["specs"]["ram_gb"] = 999
        ser["objective_specs"]["power_source"] = "hacked"
        ser["spec_field_states"]["battery_hours"] = "present"
        ser["capabilities"]["has_microphone"] = True
        ser["evaluations"]["scores"]["sound_score"] = 1.0
        ser["evaluations"]["metrics"]["sound_score"]["value"] = 1.0
        ser["migration_meta"]["removed_sentinels"].append({"hacked": True})
        ser["migration_meta"]["ambiguities"].append("hacked")
        ser["trust"]["spec_verification"] = "verified"
        ser["highlights"].append("hacked")
        ser["caveats"].append("hacked")

        orig_canon["migration_meta"]["ambiguities"].append("mutated_copy")
        orig_canon["objective_specs"]["battery_hours"] = 99

        # Authoritative source in CANONICAL_PRODUCTS and fresh reads must be untouched
        fresh_canon = get_canonical_product_by_id("hp-ath-m50x")
        fresh_ser = get_product_by_id("hp-ath-m50x")
        assert fresh_canon and fresh_ser
        self.assertIsNone(fresh_canon["objective_specs"]["battery_hours"])
        self.assertEqual(fresh_canon["capabilities"]["power_source"], "passive_wired")
        self.assertFalse(fresh_canon["capabilities"]["has_microphone"])
        self.assertEqual(fresh_canon["spec_field_states"]["battery_hours"], "not_applicable")
        self.assertEqual(fresh_canon["evaluations"]["scores"]["sound_score"], 8.9)
        self.assertEqual(fresh_canon["evaluations"]["metrics"]["sound_score"]["value"], 8.9)
        self.assertEqual(len(fresh_canon["migration_meta"]["removed_sentinels"]), 2)
        self.assertNotIn("mutated_copy", fresh_canon["migration_meta"]["ambiguities"])
        self.assertEqual(fresh_canon["trust"]["spec_verification"], "unverified")
        self.assertNotIn("ram_gb", fresh_ser["specs"])

    def test_capability_evidence_and_uncertain_assumptions_recorded(self):
        # Bose QC Ultra explicitly states "Requires battery even when cabled"
        bose = get_canonical_product_by_id("hp-bose-qc-ultra")
        assert bose
        self.assertTrue(bose["capabilities"]["requires_battery"])
        self.assertEqual(bose["spec_field_states"]["requires_battery"], "present")

        # Wireless BT+3.5mm hybrids must NOT assert cabled battery requirement without evidence
        sony = get_canonical_product_by_id("hp-sony-xm5")
        assert sony
        self.assertTrue(sony["capabilities"]["is_battery_powered"])
        self.assertIsNone(sony["capabilities"]["requires_battery"])
        self.assertEqual(sony["spec_field_states"]["requires_battery"], "missing")
        self.assertTrue(
            any("requires_battery left unknown" in a for a in sony["migration_meta"]["capability_assumptions"])
        )

        # True-wireless earbuds with no passive 3.5mm input require battery to operate
        app2 = get_canonical_product_by_id("hp-apple-app2")
        assert app2
        self.assertTrue(app2["capabilities"]["requires_battery"])

        # HD 600 lacks explicit caveat stating "no mic", so inference assumption is flagged honestly
        hd600 = get_canonical_product_by_id("hp-senn-hd600")
        assert hd600
        self.assertFalse(hd600["capabilities"]["has_microphone"])
        self.assertEqual(hd600["capabilities"]["capabilities_verification"], "unverified")
        self.assertTrue(
            any("mic_score=0.0 placeholder" in a for a in hd600["migration_meta"]["capability_assumptions"])
        )

        # AC speakers: Acton III explicit AC caveat vs inferred stationary speakers vs portable speakers
        acton = get_canonical_product_by_id("spk-marshall-acton3")
        mr4 = get_canonical_product_by_id("spk-edifier-mr4")
        jbl = get_canonical_product_by_id("spk-jbl-charge5")
        assert acton and mr4 and jbl
        self.assertTrue(
            any("explicit AC-power caveat" in a for a in acton["migration_meta"]["capability_assumptions"])
        )
        self.assertTrue(
            any("unverified" in a for a in mr4["migration_meta"]["capability_assumptions"])
        )
        self.assertIsNone(jbl["capabilities"]["requires_battery"])
        self.assertEqual(jbl["spec_field_states"]["requires_battery"], "missing")

    def test_reproducible_recommendation_parity_across_all_12_categories(self):
        try:
            from tests.step2b_baseline_fixtures import (
                STEP2B_BASELINE_FIXTURES,
                STEP2C_EXPECTED_BASELINES,
            )
        except ImportError:
            from step2b_baseline_fixtures import (
                STEP2B_BASELINE_FIXTURES,
                STEP2C_EXPECTED_BASELINES,
            )

        # Verify frozen Step 2B reference fixtures remain intact alongside Step 2C targets
        self.assertEqual(len(STEP2B_BASELINE_FIXTURES), 16)
        self.assertEqual(len(STEP2C_EXPECTED_BASELINES), 16)
        step2b_commute = next(row for row in STEP2B_BASELINE_FIXTURES if row[0] == "headphones" and row[1]["usage"] == "commute")
        self.assertIn("hp-beyer-dt770", step2b_commute[4])
        step2b_portable = next(row for row in STEP2B_BASELINE_FIXTURES if row[0] == "speakers" and row[1]["usage"] == "portable")
        self.assertEqual(step2b_portable[3], 10)

        for cat_id, answers, flags, exp_matched, exp_top_ids, exp_top1_score in STEP2C_EXPECTED_BASELINES:
            res = recommend_products(cat_id, answers, flags, limit=10)
            self.assertEqual(res["matched_count"], exp_matched, f"Matched count diff on {cat_id}: {answers}")
            got_ids = [r["id"] for r in res["recommendations"][:len(exp_top_ids)]]
            self.assertEqual(got_ids, exp_top_ids, f"Ranking diff on {cat_id}: {answers}")
            self.assertNotIn("match_score", res["recommendations"][0])
            if exp_top1_score is not None:
                self.assertEqual(res["recommendations"][0]["internal_rank_score"], exp_top1_score)

    def test_zero_sentinels_exposed_in_any_public_api_payload(self):
        client = app.test_client()
        products_resp = client.get("/api/products").get_json()["products"]
        self.assertEqual(len(products_resp), 126)

        for prod in products_resp:
            specs = prod["specs"]
            obj = prod["objective_specs"]
            if prod["id"] in WIRED_HEADPHONE_SENTINEL_IDS:
                self.assertIsNone(specs.get("battery_hours"))
                self.assertIsNone(specs.get("mic_score"))
                self.assertIsNone(obj.get("battery_hours"))
            if prod["id"] in AC_SPEAKER_SENTINEL_IDS:
                self.assertIsNone(specs.get("battery_hours"))
                self.assertIsNone(obj.get("battery_hours"))

        # Verify discoveries & search & recommend never expose removed sentinels
        disc = client.get("/api/discoveries").get_json()
        for bucket_items in disc["buckets"].values():
            for entry in bucket_items:
                p = entry["product"]
                if p["id"] in WIRED_HEADPHONE_SENTINEL_IDS or p["id"] in AC_SPEAKER_SENTINEL_IDS:
                    self.assertIsNone(p["specs"].get("battery_hours"))
                    self.assertIsNone(p["specs"].get("mic_score"))

    def test_api_compatibility_and_comparison_search_behavior(self):
        client = app.test_client()

        health = client.get("/api/health").get_json()
        self.assertEqual(health["total_products"], 126)
        self.assertEqual(health["total_categories"], 12)
        self.assertEqual(health["schema_version"], "step2b_v1")

        # Wired headphone API detail carries structured objects and ZERO sentinels
        hp_det = client.get("/api/products/hp-ath-m50x").get_json()["product"]
        self.assertIsNone(hp_det["specs"]["battery_hours"])
        self.assertIsNone(hp_det["specs"]["mic_score"])
        self.assertFalse(hp_det["capabilities"]["is_battery_powered"])
        self.assertFalse(hp_det["capabilities"]["has_microphone"])

        # AC speaker API detail carries structured objects and ZERO sentinels
        spk_det = client.get("/api/products/spk-edifier-mr4").get_json()["product"]
        self.assertIsNone(spk_det["specs"]["battery_hours"])
        self.assertFalse(spk_det["capabilities"]["is_battery_powered"])

        # Side-by-side comparison of two wired headphones and two AC speakers cleanly surfaces non-applicability
        comp_wired = compare_products("hp-ath-m50x", "hp-beyer-dt770")
        bat_row = next(r for r in comp_wired["rows"] if r["key"] == "battery_hours")
        mic_row = next(r for r in comp_wired["rows"] if r["key"] == "mic_score")
        self.assertEqual(bat_row["value_a"], "Wired — no battery required")
        self.assertEqual(bat_row["winner"], "tie")
        self.assertEqual(mic_row["value_a"], "None (wired audio only)")
        self.assertEqual(mic_row["winner"], "tie")

        comp_ac = compare_products("spk-edifier-mr4", "spk-yamaha-hs5")
        spk_bat = next(r for r in comp_ac["rows"] if r["key"] == "battery_hours")
        self.assertEqual(spk_bat["value_a"], "AC powered — no internal battery")
        self.assertEqual(spk_bat["winner"], "tie")

        # Search does not match removed sentinel "99" on wired headphones or "None" from null specs
        s_99 = search_catalog("99")
        matched_99_ids = {p["id"] for p in s_99["exact_matches"]}
        for wired_pid in WIRED_HEADPHONE_SENTINEL_IDS:
            self.assertNotIn(wired_pid, matched_99_ids)
        s_none = search_catalog("None")
        self.assertNotIn("hp-ath-m50x", {p["id"] for p in s_none["exact_matches"]})

    def test_recommender_bridge_preserves_baselines_without_exposing_sentinels(self):
        # Step 2C completely removes artificial bridge constants (99 / 0.0) from recommender feature rows
        hp_wired = get_canonical_product_by_id("hp-ath-m50x")
        assert hp_wired
        row = extract_recommender_feature_row(hp_wired)
        self.assertIsNone(row["battery_hours"])
        self.assertIsNone(row["mic_score"])
        self.assertFalse(row["has_microphone"])
        self.assertFalse(row["is_battery_powered"])
        self.assertIsNone(hp_wired["objective_specs"]["battery_hours"])
        self.assertIsNone(get_product_by_id("hp-ath-m50x")["specs"]["battery_hours"])

        # Verify studio wired headphone survey succeeds cleanly with zero TypeError on None battery_hours/mic_score
        rec_studio = recommend_products(
            "headphones",
            {"usage": "studio", "budget": "no_limit", "anc_need": "none", "connectivity": "wired"},
            {"budget": False, "connectivity": True},
        )
        self.assertEqual([r["id"] for r in rec_studio["recommendations"]], ["hp-senn-hd600", "hp-beyer-dt770", "hp-ath-m50x"])
        for rec in rec_studio["recommendations"]:
            self.assertIsNone(rec["specs"]["battery_hours"])
            self.assertIsNone(rec["specs"]["mic_score"])


if __name__ == "__main__":
    unittest.main()
