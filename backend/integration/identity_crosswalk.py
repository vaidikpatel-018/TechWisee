"""Resolve exact fixture configurations through an explicit reviewed crosswalk."""

from collections import Counter
from dataclasses import dataclass
import re
from urllib.parse import urlsplit

from backend.categories.spec_schemas import get_category_schema
from backend.db.gtin import normalize_gtin
from backend.integration.contracts import HEX_DIGEST, fixture_url, require_fields, text, utc_stamp
from backend.normalization.ingestion import _spec_value


MATERIAL = {
    "laptops": {"processor", "gpu", "ram_gb", "storage_gb"},
    "smartphones": {"processor", "ram_gb", "storage_gb", "color"},
    "monitors": {"size_in", "resolution_label", "panel_type", "refresh_hz"},
    "keyboards": {"layout", "switch_type", "connectivity", "color"},
    "headphones": {"form_factor", "connectivity", "color"},
    "televisions": {"size_in", "resolution", "panel_type", "refresh_hz"},
    "cameras": {"sensor_format", "body_or_kit"},
}


@dataclass(frozen=True)
class Listing:
    configuration_id: str
    url: str
    retailer_id: str
    seller: str
    seller_id: str
    listing_id: str

    @property
    def host(self):
        return urlsplit(self.url).hostname


def same_material(left, right):
    if isinstance(left, (bool, int, float)) and isinstance(right, (bool, int, float)):
        return isinstance(left, bool) == isinstance(right, bool) and left == right
    return isinstance(left, str) and isinstance(right, str) and left.casefold() == right.casefold()


def _identity(raw):
    require_fields(raw, "category brand_id family_id mpn gtin market material")
    if raw["market"] != "IN":
        raise ValueError("Explicit Indian market is required")
    category = text(raw["category"])
    if category not in MATERIAL:
        raise ValueError("Unsupported fixture identity category")
    mpn = text(raw["mpn"], max_length=80)
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9./#_-]{1,79}", mpn):
        raise ValueError("Expected an explicit full MPN")
    gtin = normalize_gtin(raw["gtin"])["gtin_14"] if raw["gtin"] is not None else None
    material = raw["material"]
    schema = get_category_schema(category, external=True).field_map()
    permitted = set(schema) | {"color", "body_or_kit"}
    if not isinstance(material, dict) or not MATERIAL[category] <= material.keys() or not material.keys() <= permitted:
        raise ValueError("Missing or unknown configuration material")
    for key, value in material.items():
        if key in schema:
            if not same_material(_spec_value(schema[key], value), value):
                raise ValueError("Configuration attributes must be typed normalized values")
        else:
            text(value)
    return (category, text(raw["brand_id"]), text(raw["family_id"]), mpn.casefold(), gtin), material


def _row(row, now):
    require_fields(row, "product_id name catalogue observed review listing")
    product_id = text(row["product_id"])
    if not product_id.startswith("fixture-"):
        raise ValueError("Fixture product IDs are required")
    catalogue, material = _identity(row["catalogue"])
    observed, observed_material = _identity(row["observed"])
    if catalogue != observed or material.keys() != observed_material.keys() or any(
        not same_material(value, observed_material[field]) for field, value in material.items()
    ):
        raise ValueError("Catalogue and source-backed configuration differ")
    require_fields(row["review"], "scope evidence granted expires_at")
    review = row["review"]
    if review["scope"] != "exact_retailer_listing" or not text(review["evidence"]).startswith("synthetic:"):
        raise ValueError("Reviewed exact retailer scope is required")
    require_fields(review["granted"], "private_preview recommendations comparison history")
    if any(type(value) is not bool for value in review["granted"].values()):
        raise ValueError("Fixture grants must be explicit")
    listing = row["listing"]
    require_fields(listing, "configuration_id url retailer_id seller seller_id listing_id item_condition currency")
    if not HEX_DIGEST.fullmatch(text(listing["configuration_id"])) or listing["item_condition"] != "new" or listing["currency"] != "INR":
        raise ValueError("Unresolved listing fingerprint, condition or currency")
    bound = Listing(text(listing["configuration_id"]), fixture_url(listing["url"]), text(listing["retailer_id"]),
                    text(listing["seller"]), text(listing["seller_id"]), text(listing["listing_id"]))
    if not bound.retailer_id.startswith("fixture-") or not bound.seller_id.startswith("fixture-"):
        raise ValueError("Retailer and seller fixture identities are required")
    return product_id, text(row["name"]), catalogue, material, bound, review["granted"], utc_stamp(review["expires_at"]) > now


def reviewed_rows(payload, now):
    require_fields(payload, "schema_version evidence_mode entries")
    if type(payload["schema_version"]) is not int or payload["schema_version"] != 1 or payload["evidence_mode"] != "synthetic":
        raise ValueError("Only the synthetic crosswalk version 1 is supported")
    entries = payload["entries"]
    if not isinstance(entries, list) or len(entries) > 30:
        raise ValueError("Crosswalk is oversized")
    parsed = [_row(row, now) for row in entries]
    product_ids = Counter(row[0] for row in parsed)
    configurations = Counter(row[4].configuration_id for row in parsed)
    listing_keys = Counter((row[4].url, row[4].seller, row[4].listing_id) for row in parsed)
    canonical = Counter(row[2][:4] for row in parsed)
    return {
        product_id: {"id": product_id, "name": name, "category": identity[0], "brand": identity[1],
                     "objective_specs": {key: value for key, value in specs.items()
                                         if key in get_category_schema(identity[0], external=True).field_map()},
                     "listing": listing, "grants": grants}
        for product_id, name, identity, specs, listing, grants, active in parsed
        if active and grants["private_preview"] and product_ids[product_id] == configurations[listing.configuration_id] == 1
        and listing_keys[listing.url, listing.seller, listing.listing_id] == canonical[identity[:4]] == 1
    }
