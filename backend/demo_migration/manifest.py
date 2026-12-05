"""
Source Extraction & Deterministic Manifest Generation for Demo Data Migration (Step 4C).

Reads directly from the single authoritative canonical Python demo datasets
(`CATEGORIES`, `CANONICAL_PRODUCTS`, `DEMO_PRICE_RADAR`, `QUARANTINED_PRICE_RADAR`,
`DEMO_PRICE_HISTORY`, `QUARANTINED_PRICE_HISTORY`) without maintaining a second copy.
"""

import copy
from dataclasses import dataclass
import hashlib
import json
from typing import Any, Dict, List, Optional, Tuple

from backend.categories.registry import CATEGORIES
from backend.categories.spec_schemas import get_category_schema
from backend.data.catalog import CANONICAL_PRODUCTS, DATA_SOURCE, LAST_UPDATED
from backend.data.compat import SCHEMA_VERSION_STEP2B
from backend.data.price_history import DEMO_PRICE_HISTORY, QUARANTINED_PRICE_HISTORY
from backend.data.price_radar import (
    DEMO_PRICE_RADAR,
    QUARANTINED_PRICE_RADAR,
    RADAR_DISCLOSURE,
)

DEMO_SEED_VERSION = "step4c_demo_seed_v1"
DEMO_SOURCE_KEY = "techwisee_demo_reference_catalog"
EXPECTED_CATALOG_PRODUCT_IDS_SHA256 = (
    "81753beeb937e913b4f5278d2893e00dc377aec560589b56d1d322901ae6f850"
)


def _canonical_json(payload: Any) -> str:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def compute_product_ids_checksum(products: List[Dict[str, Any]]) -> str:
    """Compute SHA-256 over comma-joined ordered canonical product IDs."""
    joined = ",".join(str(p["id"]) for p in products)
    return hashlib.sha256(joined.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class DemoSourceManifest:
    """Immutable deterministic snapshot of all demo datasets and integrity checksums."""

    seed_version: str
    source_key: str
    source_display_name: str
    schema_version: str
    last_updated: str
    radar_disclosure: str
    product_ids_sha256: str
    manifest_checksum_sha256: str
    expected_counts: Dict[str, int]
    categories: Tuple[Dict[str, Any], ...]
    brands: Tuple[str, ...]
    products: Tuple[Dict[str, Any], ...]
    active_offers: Dict[str, Dict[str, Any]]
    quarantined_offers: Dict[str, Dict[str, Any]]
    active_history: Dict[str, List[Dict[str, Any]]]
    quarantined_history: Dict[str, Dict[str, Any]]
    retailers: Tuple[str, ...]

    def to_summary_dict(self) -> Dict[str, Any]:
        return {
            "seed_version": self.seed_version,
            "source_key": self.source_key,
            "source_display_name": self.source_display_name,
            "schema_version": self.schema_version,
            "last_updated": self.last_updated,
            "product_ids_sha256": self.product_ids_sha256,
            "manifest_checksum_sha256": self.manifest_checksum_sha256,
            "expected_counts": dict(self.expected_counts),
        }


def build_demo_source_manifest(
    *,
    seed_version: str = DEMO_SEED_VERSION,
    products: Optional[List[Dict[str, Any]]] = None,
    active_offers: Optional[Dict[str, Dict[str, Any]]] = None,
    quarantined_offers: Optional[Dict[str, Dict[str, Any]]] = None,
    active_history: Optional[Dict[str, List[Dict[str, Any]]]] = None,
    quarantined_history: Optional[Dict[str, Dict[str, Any]]] = None,
) -> DemoSourceManifest:
    """
    Extract canonical demo datasets and build a deterministic manifest with checksums.
    Optional overrides exist strictly for unit/integration testing of changed checksums.
    """
    src_products = copy.deepcopy(CANONICAL_PRODUCTS if products is None else products)
    src_active_offers = copy.deepcopy(
        DEMO_PRICE_RADAR if active_offers is None else active_offers
    )
    src_quar_offers = copy.deepcopy(
        QUARANTINED_PRICE_RADAR if quarantined_offers is None else quarantined_offers
    )
    src_active_hist = copy.deepcopy(
        DEMO_PRICE_HISTORY if active_history is None else active_history
    )
    src_quar_hist = copy.deepcopy(
        QUARANTINED_PRICE_HISTORY if quarantined_history is None else quarantined_history
    )

    categories_list: List[Dict[str, Any]] = []
    for order_idx, (cat_id, cat_obj) in enumerate(CATEGORIES.items(), start=1):
        schema = get_category_schema(cat_id)
        categories_list.append(
            {
                "id": cat_id,
                "name": str(cat_obj["name"]),
                "slug": cat_id,
                "display_order": order_idx,
                "active_schema_version": SCHEMA_VERSION_STEP2B,
                "detailed_normalization": bool(schema.detailed_normalization),
            }
        )

    brands_sorted = sorted({str(p["brand"]).strip() for p in src_products})

    retailer_names = set()
    for entry in src_active_offers.values():
        for offer in entry.get("offers", []):
            retailer_names.add(str(offer["retailer"]).strip())
    for q_entry in src_quar_offers.values():
        orig = q_entry.get("original_entry") or {}
        for offer in orig.get("offers", []):
            retailer_names.add(str(offer["retailer"]).strip())
    retailers_sorted = sorted(retailer_names)

    eval_slots = sum(
        len((p.get("evaluations") or {}).get("metrics") or {}) for p in src_products
    )
    active_offer_count = sum(len(v.get("offers", [])) for v in src_active_offers.values())
    quar_offer_count = sum(
        len((v.get("original_entry") or {}).get("offers", []))
        for v in src_quar_offers.values()
    )
    active_hist_count = sum(len(v) for v in src_active_hist.values())
    quar_hist_count = sum(len(v.get("history", [])) for v in src_quar_hist.values())
    quarantine_record_count = len(src_quar_offers) + len(src_quar_hist)

    product_ids_sha = compute_product_ids_checksum(src_products)
    counts: Dict[str, int] = {
        "categories": len(categories_list),
        "brands": len(brands_sorted),
        "product_families": len(src_products),
        "product_variants": len(src_products),
        "product_evaluations": eval_slots,
        "retailers": len(retailers_sorted),
        "active_offer_variants": len(src_active_offers),
        "active_offers": active_offer_count,
        "quarantined_offer_variants": len(src_quar_offers),
        "quarantined_offers": quar_offer_count,
        "total_offers": active_offer_count + quar_offer_count,
        "active_history_variants": len(src_active_hist),
        "active_price_observations": active_hist_count,
        "quarantined_history_variants": len(src_quar_hist),
        "quarantined_price_observations": quar_hist_count,
        "total_price_observations": active_hist_count + quar_hist_count,
        "quarantine_records": quarantine_record_count,
    }

    hash_payload = {
        "seed_version": seed_version,
        "source_key": DEMO_SOURCE_KEY,
        "source_display_name": DATA_SOURCE,
        "schema_version": SCHEMA_VERSION_STEP2B,
        "last_updated": LAST_UPDATED,
        "product_ids_sha256": product_ids_sha,
        "categories": categories_list,
        "brands": brands_sorted,
        "retailers": retailers_sorted,
        "products": src_products,
        "active_offers": list(src_active_offers.items()),
        "quarantined_offers": list(src_quar_offers.items()),
        "active_history": list(src_active_hist.items()),
        "quarantined_history": list(src_quar_hist.items()),
    }
    manifest_sha = hashlib.sha256(_canonical_json(hash_payload).encode("utf-8")).hexdigest()

    return DemoSourceManifest(
        seed_version=seed_version,
        source_key=DEMO_SOURCE_KEY,
        source_display_name=DATA_SOURCE,
        schema_version=SCHEMA_VERSION_STEP2B,
        last_updated=LAST_UPDATED,
        radar_disclosure=RADAR_DISCLOSURE,
        product_ids_sha256=product_ids_sha,
        manifest_checksum_sha256=manifest_sha,
        expected_counts=counts,
        categories=tuple(categories_list),
        brands=tuple(brands_sorted),
        products=tuple(src_products),
        active_offers=src_active_offers,
        quarantined_offers=src_quar_offers,
        active_history=src_active_hist,
        quarantined_history=src_quar_hist,
        retailers=tuple(retailers_sorted),
    )
