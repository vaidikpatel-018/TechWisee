"""
Indexed In-Memory Implementations of TechWisee Repository Contracts (Step 3).

Provides the default runtime persistence backing over existing canonical catalog,
Price Radar, and monthly reference price history datasets with:
- One-time index and view construction at initialization (never rebuilding all
  126 canonical records during ordinary queries).
- Defensive `deepcopy` isolation so callers cannot corrupt shared repository state.
- Explicit input & source failure validation cleanly distinct from missing records.
- Default exclusion of quarantined offer/history variant conflicts.
"""

import copy
from datetime import date, datetime, timezone
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

from backend.data.catalog import CANONICAL_PRODUCTS, DATA_SOURCE, LAST_UPDATED
from backend.data.compat import SCHEMA_VERSION_STEP2B, build_legacy_specs_view, format_product_title
from backend.data.price_history import DEMO_PRICE_HISTORY, QUARANTINED_PRICE_HISTORY
from backend.data.price_radar import (
    DEMO_PRICE_RADAR,
    QUARANTINED_PRICE_RADAR,
    RADAR_DISCLOSURE,
)
from backend.repositories._validation import (
    parse_date_arg as _parse_date_arg,
    validate_id_sequence as _validate_id_sequence,
    validate_max_price as _validate_max_price,
    validate_non_empty_id as _validate_non_empty_id,
    validate_optional_string_filter as _validate_optional_string_filter,
    validate_pagination as _validate_pagination,
)
from backend.repositories.exceptions import (
    DataSourceUnavailableError,
    InvalidRepositoryQueryError,
)


def _prepare_canonical_pair(raw: Dict[str, Any]) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """Produce isolated canonical-only and legacy-compatible serialized copies once."""
    base = copy.deepcopy(raw)
    base.pop("specs", None)
    raw_name = base.get("model") or base.get("full_name") or base.get("name") or ""
    if base.get("brand") is not None or raw_name:
        base["full_name"] = format_product_title(base.get("brand"), raw_name)
    with_legacy = copy.deepcopy(base)
    if "objective_specs" in with_legacy or "evaluations" in with_legacy:
        with_legacy["specs"] = build_legacy_specs_view(with_legacy)
    elif isinstance(raw.get("specs"), dict):
        with_legacy["specs"] = copy.deepcopy(raw["specs"])
    else:
        with_legacy["specs"] = {}
    return base, with_legacy


class InMemoryProductRepository:
    """Indexed in-memory repository storing canonical + compatibility product views."""

    def __init__(
        self,
        products: Optional[Sequence[Dict[str, Any]]] = None,
        *,
        data_source: str = DATA_SOURCE,
        data_origin: str = "demo",
        last_updated: str = LAST_UPDATED,
        schema_version: str = SCHEMA_VERSION_STEP2B,
        is_demo_data: bool = True,
        available: bool = True,
        preview_mode: bool = False,
        preview_label: Optional[str] = None,
        catalogue_mode: str = "default",
    ) -> None:
        if catalogue_mode not in {"default", "real_only"}:
            raise InvalidRepositoryQueryError(f"Unsupported catalogue_mode={catalogue_mode!r}.")
        self._available = bool(available)
        self._catalogue_mode = catalogue_mode
        self._metadata: Dict[str, Any] = {
            "data_source": data_source,
            "data_origin": "external" if catalogue_mode == "real_only" else data_origin,
            "last_updated": last_updated,
            "schema_version": schema_version,
            "is_demo_data": False if catalogue_mode == "real_only" else is_demo_data,
        }
        if catalogue_mode == "real_only":
            self._metadata["catalogue_mode"] = "real_only"
        if preview_mode:
            self._metadata["preview_mode"] = True
            self._metadata["preview_label"] = preview_label or "Private Local Catalogue Preview"
        source_records = CANONICAL_PRODUCTS if products is None else list(products)
        if catalogue_mode == "real_only":
            source_records = [
                rec for rec in source_records
                if rec.get("is_demo") is False
                and rec.get("data_origin") == "external"
                and isinstance(rec.get("publication"), dict)
                and rec["publication"].get("eligible") is True
                and (rec["publication"].get("capabilities") or {}).get("search_and_discovery") is True
            ]
        self._ordered_ids: List[str] = []
        self._canonical_by_id: Dict[str, Dict[str, Any]] = {}
        self._legacy_by_id: Dict[str, Dict[str, Any]] = {}
        self._ids_by_category: Dict[str, List[str]] = {}
        self._brands_by_category: Dict[str, List[str]] = {}
        brands_acc: Dict[str, set] = {}

        for raw in source_records:
            pid = _validate_non_empty_id(raw.get("id"), label="product record id")
            if pid in self._canonical_by_id:
                raise DataSourceUnavailableError(f"Duplicate product ID in backing store: {pid}")
            canon_rec, legacy_rec = _prepare_canonical_pair(raw)
            cat = str(canon_rec.get("category") or "")
            brand = str(canon_rec.get("brand") or "").strip()

            self._ordered_ids.append(pid)
            self._canonical_by_id[pid] = canon_rec
            self._legacy_by_id[pid] = legacy_rec
            self._ids_by_category.setdefault(cat, []).append(pid)
            if brand:
                brands_acc.setdefault(cat, set()).add(brand)

        self._brands_by_category = {cat: sorted(bset) for cat, bset in brands_acc.items()}

    def _ensure_available(self) -> None:
        if not self._available:
            raise DataSourceUnavailableError("In-memory product repository is marked unavailable.")

    def get_metadata(self) -> Dict[str, Any]:
        self._ensure_available()
        return copy.deepcopy(self._metadata)

    @property
    def is_private_preview(self) -> bool:
        return bool(self._metadata.get("preview_mode"))

    def get_by_id(
        self,
        product_id: str,
        *,
        include_legacy_specs: bool = True,
    ) -> Optional[Dict[str, Any]]:
        self._ensure_available()
        pid = _validate_non_empty_id(product_id, label="product_id")
        store = self._legacy_by_id if include_legacy_specs else self._canonical_by_id
        rec = store.get(pid)
        return copy.deepcopy(rec) if rec is not None else None

    def get_by_ids(
        self,
        product_ids: Sequence[str],
        *,
        include_legacy_specs: bool = True,
    ) -> Dict[str, Dict[str, Any]]:
        self._ensure_available()
        cleaned = _validate_id_sequence(product_ids)
        store = self._legacy_by_id if include_legacy_specs else self._canonical_by_id
        return {pid: copy.deepcopy(store[pid]) for pid in cleaned if pid in store}

    def _filter_ids(
        self,
        candidate_ids: Sequence[str],
        *,
        brand: Optional[str] = None,
        max_price: Optional[int] = None,
    ) -> List[str]:
        max_price = _validate_max_price(max_price)
        brand_low = _validate_optional_string_filter(brand, "brand")

        matched: List[str] = []
        for pid in candidate_ids:
            rec = self._canonical_by_id[pid]
            if brand_low is not None and str(rec.get("brand") or "").strip().lower() != brand_low:
                continue
            if max_price is not None:
                p_val = rec.get("price")
                if p_val is None or p_val > max_price:
                    continue
            matched.append(pid)
        return matched

    def list_by_category(
        self,
        category_id: str,
        *,
        brand: Optional[str] = None,
        max_price: Optional[int] = None,
        offset: int = 0,
        limit: Optional[int] = None,
        include_legacy_specs: bool = True,
    ) -> List[Dict[str, Any]]:
        self._ensure_available()
        cat = _validate_non_empty_id(category_id, label="category_id")
        off, lim = _validate_pagination(offset, limit)
        raw_ids = self._ids_by_category.get(cat, [])
        filtered = self._filter_ids(raw_ids, brand=brand, max_price=max_price)
        window = filtered[off : off + lim] if lim is not None else filtered[off:]
        store = self._legacy_by_id if include_legacy_specs else self._canonical_by_id
        return [copy.deepcopy(store[pid]) for pid in window]

    def list_all(
        self,
        *,
        category_ids: Optional[Sequence[str]] = None,
        brand: Optional[str] = None,
        max_price: Optional[int] = None,
        offset: int = 0,
        limit: Optional[int] = None,
        include_legacy_specs: bool = True,
    ) -> List[Dict[str, Any]]:
        self._ensure_available()
        off, lim = _validate_pagination(offset, limit)
        if category_ids is not None:
            cats = set(_validate_id_sequence(category_ids, label="category_ids"))
            base_ids = [pid for pid in self._ordered_ids if self._canonical_by_id[pid].get("category") in cats]
        else:
            base_ids = self._ordered_ids

        filtered = self._filter_ids(base_ids, brand=brand, max_price=max_price)
        window = filtered[off : off + lim] if lim is not None else filtered[off:]
        store = self._legacy_by_id if include_legacy_specs else self._canonical_by_id
        return [copy.deepcopy(store[pid]) for pid in window]

    def count(
        self,
        *,
        category_id: Optional[str] = None,
        brand: Optional[str] = None,
        max_price: Optional[int] = None,
    ) -> int:
        self._ensure_available()
        if category_id is not None:
            cat = _validate_non_empty_id(category_id, label="category_id")
            base_ids = self._ids_by_category.get(cat, [])
        else:
            base_ids = self._ordered_ids
        if brand is None and max_price is None:
            return len(base_ids)
        return len(self._filter_ids(base_ids, brand=brand, max_price=max_price))

    def get_category_counts(self) -> Dict[str, int]:
        self._ensure_available()
        return {cat: len(ids) for cat, ids in self._ids_by_category.items()}

    def get_brands_by_category(self, category_id: str) -> List[str]:
        self._ensure_available()
        cat = _validate_non_empty_id(category_id, label="category_id")
        return list(self._brands_by_category.get(cat, []))


def _is_offer_available(offer: Dict[str, Any]) -> bool:
    if "is_available" in offer and offer["is_available"] is not None:
        return bool(offer["is_available"])
    status = offer.get("availability_status")
    if status is not None:
        return status in ("in_stock", "limited_stock")
    low = str(offer.get("availability") or "").strip().lower()
    return low not in ("", "unknown") and "out of stock" not in low and "unavailable" not in low


class InMemoryOfferRepository:
    """Indexed in-memory repository for exact-variant retailer offers & quarantines."""

    def __init__(
        self,
        active_entries: Optional[Dict[str, Dict[str, Any]]] = None,
        quarantined_entries: Optional[Dict[str, Dict[str, Any]]] = None,
        *,
        product_categories: Optional[Dict[str, str]] = None,
        disclosure: str = RADAR_DISCLOSURE,
        currency: str = "INR",
        available: bool = True,
    ) -> None:
        self._available = bool(available)
        self._disclosure = disclosure
        self._currency = currency

        raw_active = DEMO_PRICE_RADAR if active_entries is None else active_entries
        raw_quarantined = QUARANTINED_PRICE_RADAR if quarantined_entries is None else quarantined_entries

        if product_categories is not None:
            self._category_by_pid = dict(product_categories)
        else:
            self._category_by_pid = {c["id"]: c["category"] for c in CANONICAL_PRODUCTS}

        self._active_by_pid: Dict[str, Dict[str, Any]] = {}
        for pid, entry in raw_active.items():
            clean_pid = _validate_non_empty_id(pid, label="offer entry product_id")
            offers_norm: List[Dict[str, Any]] = []
            for o in entry.get("offers", []):
                norm_o = copy.deepcopy(dict(o))
                norm_o.setdefault("currency", currency)
                offers_norm.append(norm_o)
            self._active_by_pid[clean_pid] = {
                "product_id": clean_pid,
                "variant_label": entry.get("variant_label"),
                "currency": entry.get("currency", currency),
                "status": "active",
                "is_quarantined": False,
                "offers": offers_norm,
            }
        self._active_order = [pid for pid in self._category_by_pid if pid in self._active_by_pid]
        self._active_order.extend(sorted(self._active_by_pid.keys() - self._category_by_pid.keys()))

        self._quarantined_by_pid: Dict[str, Dict[str, Any]] = {
            _validate_non_empty_id(pid, label="quarantined offer product_id"): copy.deepcopy(dict(entry))
            for pid, entry in raw_quarantined.items()
        }

    def _ensure_available(self) -> None:
        if not self._available:
            raise DataSourceUnavailableError("In-memory offer repository is marked unavailable.")

    def get_disclosure(self) -> str:
        self._ensure_available()
        return self._disclosure

    @staticmethod
    def _filter_offers(
        offers: List[Dict[str, Any]],
        *,
        include_unavailable: bool,
        include_stale: bool,
        include_unverified: bool,
    ) -> List[Dict[str, Any]]:
        filtered: List[Dict[str, Any]] = []
        for o in offers:
            verification = str(o.get("offer_verification", "unverified")).lower()
            is_avail = _is_offer_available(o)
            if not include_unavailable and (not is_avail or verification == "unavailable"):
                continue
            if not include_stale and (verification == "stale" or bool(o.get("is_stale"))):
                continue
            if not include_unverified and verification == "unverified":
                continue
            filtered.append(o)
        return filtered

    def get_variant_offers(
        self,
        product_id: str,
        *,
        include_quarantined: bool = False,
        include_unavailable: bool = True,
        include_stale: bool = True,
        include_unverified: bool = True,
    ) -> Optional[Dict[str, Any]]:
        self._ensure_available()
        pid = _validate_non_empty_id(product_id, label="product_id")
        active = self._active_by_pid.get(pid)
        if active is not None:
            copied = copy.deepcopy(active)
            copied["offers"] = self._filter_offers(
                copied["offers"],
                include_unavailable=include_unavailable,
                include_stale=include_stale,
                include_unverified=include_unverified,
            )
            return copied
        if include_quarantined and pid in self._quarantined_by_pid:
            q = copy.deepcopy(self._quarantined_by_pid[pid])
            orig = q.get("original_entry") or {}
            offers_norm = []
            for o in orig.get("offers", []):
                norm_o = copy.deepcopy(dict(o))
                norm_o.setdefault("currency", self._currency)
                offers_norm.append(norm_o)
            return {
                "product_id": pid,
                "variant_label": orig.get("variant_label"),
                "currency": self._currency,
                "status": "quarantined",
                "is_quarantined": True,
                "quarantine_reason": q.get("conflict_reason"),
                "conflicting_fields": list(q.get("conflicting_fields") or []),
                "offers": self._filter_offers(
                    offers_norm,
                    include_unavailable=include_unavailable,
                    include_stale=include_stale,
                    include_unverified=include_unverified,
                ),
            }
        return None

    def get_offers_by_product_ids(
        self,
        product_ids: Sequence[str],
        *,
        include_quarantined: bool = False,
        include_unavailable: bool = True,
        include_stale: bool = True,
        include_unverified: bool = True,
    ) -> Dict[str, Dict[str, Any]]:
        self._ensure_available()
        cleaned = _validate_id_sequence(product_ids)
        out: Dict[str, Dict[str, Any]] = {}
        for pid in cleaned:
            entry = self.get_variant_offers(
                pid,
                include_quarantined=include_quarantined,
                include_unavailable=include_unavailable,
                include_stale=include_stale,
                include_unverified=include_unverified,
            )
            if entry is not None:
                out[pid] = entry
        return out

    def list_active_variant_entries(
        self,
        *,
        category_ids: Optional[Sequence[str]] = None,
        product_ids: Optional[Sequence[str]] = None,
        offset: int = 0,
        limit: Optional[int] = None,
    ) -> List[Dict[str, Any]]:
        self._ensure_available()
        off, lim = _validate_pagination(offset, limit)
        cat_filter = set(_validate_id_sequence(category_ids, label="category_ids")) if category_ids is not None else None
        pid_filter = set(_validate_id_sequence(product_ids, label="product_ids")) if product_ids is not None else None

        matched_pids: List[str] = []
        for pid in self._active_order:
            if pid_filter is not None and pid not in pid_filter:
                continue
            if cat_filter is not None and self._category_by_pid.get(pid) not in cat_filter:
                continue
            matched_pids.append(pid)

        window = matched_pids[off : off + lim] if lim is not None else matched_pids[off:]
        return [copy.deepcopy(self._active_by_pid[pid]) for pid in window]

    def get_quarantined_entry(self, product_id: str) -> Optional[Dict[str, Any]]:
        self._ensure_available()
        pid = _validate_non_empty_id(product_id, label="product_id")
        entry = self._quarantined_by_pid.get(pid)
        return copy.deepcopy(entry) if entry is not None else None

    def get_quarantined_by_product_ids(self, product_ids: Sequence[str]) -> Dict[str, Dict[str, Any]]:
        self._ensure_available()
        cleaned = _validate_id_sequence(product_ids)
        return {pid: copy.deepcopy(self._quarantined_by_pid[pid]) for pid in cleaned if pid in self._quarantined_by_pid}

    def count_active_variants(self) -> int:
        self._ensure_available()
        return len(self._active_by_pid)

    def count_quarantined_variants(self) -> int:
        self._ensure_available()
        return len(self._quarantined_by_pid)


def _observation_date(point: Dict[str, Any]) -> date:
    observed_date = _parse_date_arg(point.get("observed_date"), "observed_date")
    return observed_date or date(int(point["year"]), int(point["month"]), 1)


def _observation_order(point: Dict[str, Any]) -> Tuple[date, float]:
    observed_date = _observation_date(point)
    observed_at = point.get("observed_at")
    if not observed_at:
        return observed_date, float("-inf")
    stamp = observed_at if isinstance(observed_at, datetime) else datetime.fromisoformat(observed_at.replace("Z", "+00:00"))
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=timezone.utc)
    return observed_date, stamp.timestamp()


class InMemoryPriceHistoryRepository:
    """Indexed in-memory repository storing chronological historical price points."""

    def __init__(
        self,
        active_series: Optional[Dict[str, Sequence[Dict[str, Any]]]] = None,
        quarantined_series: Optional[Dict[str, Dict[str, Any]]] = None,
        *,
        data_origin: str = "demo",
        currency: str = "INR",
        available: bool = True,
    ) -> None:
        self._available = bool(available)
        self._currency = currency
        self._data_origin = data_origin
        raw_active = DEMO_PRICE_HISTORY if active_series is None else active_series
        raw_quarantined = QUARANTINED_PRICE_HISTORY if quarantined_series is None else quarantined_series

        self._active_by_pid: Dict[str, List[Dict[str, Any]]] = {}
        for pid, points in raw_active.items():
            clean_pid = _validate_non_empty_id(pid, label="history product_id")
            normalized = [self._serialize_point(pt) for pt in points]
            normalized.sort(key=_observation_order)
            self._active_by_pid[clean_pid] = normalized

        self._quarantined_by_pid: Dict[str, Dict[str, Any]] = {}
        for pid, q_entry in raw_quarantined.items():
            clean_pid = _validate_non_empty_id(pid, label="quarantined history product_id")
            q_copy = copy.deepcopy(dict(q_entry))
            if isinstance(q_copy.get("history"), list):
                q_copy["history"].sort(key=_observation_order)
            self._quarantined_by_pid[clean_pid] = q_copy

    def _ensure_available(self) -> None:
        if not self._available:
            raise DataSourceUnavailableError("In-memory price history repository is marked unavailable.")

    def _serialize_point(self, point: Dict[str, Any]) -> Dict[str, Any]:
        result = copy.deepcopy(dict(point))
        result.setdefault("retailer", None)
        result.setdefault("currency", self._currency)
        result.setdefault("data_origin", self._data_origin)
        result.setdefault("verification_status", "unverified")
        return result

    def get_history(
        self,
        product_id: str,
        *,
        retailer: Optional[str] = None,
        start_date: Optional[Union[date, str]] = None,
        end_date: Optional[Union[date, str]] = None,
        include_quarantined: bool = False,
    ) -> List[Dict[str, Any]]:
        self._ensure_available()
        pid = _validate_non_empty_id(product_id, label="product_id")
        start_d = _parse_date_arg(start_date, "start_date")
        end_d = _parse_date_arg(end_date, "end_date")
        if start_d is not None and end_d is not None and start_d > end_d:
            raise InvalidRepositoryQueryError("start_date cannot be after end_date.")
        retailer_low = _validate_optional_string_filter(retailer, "retailer")

        points = self._active_by_pid.get(pid)
        quarantined = points is None and include_quarantined and pid in self._quarantined_by_pid
        if quarantined:
            points = self._quarantined_by_pid[pid].get("history", [])
        if not points:
            return []

        result: List[Dict[str, Any]] = []
        for pt in points:
            observed_date = _observation_date(pt)
            monthly = pt.get("observation_granularity", "month") == "month"
            lower_bound = start_d.replace(day=1) if start_d is not None and monthly else start_d
            if lower_bound is not None and observed_date < lower_bound:
                continue
            if end_d is not None and observed_date > end_d:
                continue
            if retailer_low is not None:
                pt_ret = pt.get("retailer")
                if not pt_ret or str(pt_ret).strip().lower() != retailer_low:
                    continue
            result.append(self._serialize_point(pt) if quarantined else copy.deepcopy(pt))
        return result

    def get_histories_by_product_ids(
        self,
        product_ids: Sequence[str],
        *,
        retailer: Optional[str] = None,
        start_date: Optional[Union[date, str]] = None,
        end_date: Optional[Union[date, str]] = None,
    ) -> Dict[str, List[Dict[str, Any]]]:
        self._ensure_available()
        cleaned = _validate_id_sequence(product_ids)
        # Validate shared filters even when there is no matching product.
        start_d = _parse_date_arg(start_date, "start_date")
        end_d = _parse_date_arg(end_date, "end_date")
        if start_d is not None and end_d is not None and start_d > end_d:
            raise InvalidRepositoryQueryError("start_date cannot be after end_date.")
        _validate_optional_string_filter(retailer, "retailer")
        return {
            pid: points
            for pid in cleaned
            if (points := self.get_history(pid, retailer=retailer, start_date=start_d, end_date=end_d))
        }

    def get_quarantined_history(self, product_id: str) -> Optional[Dict[str, Any]]:
        self._ensure_available()
        pid = _validate_non_empty_id(product_id, label="product_id")
        entry = self._quarantined_by_pid.get(pid)
        return copy.deepcopy(entry) if entry is not None else None

    def count_history_points_by_product_ids(self, product_ids: Sequence[str]) -> Dict[str, int]:
        """Summarize active observations without copying their payloads."""
        self._ensure_available()
        return {
            pid: len(self._active_by_pid[pid]) for pid in _validate_id_sequence(product_ids)
            if self._active_by_pid.get(pid)
        }

    def get_quarantined_by_product_ids(self, product_ids: Sequence[str]) -> Dict[str, Dict[str, Any]]:
        self._ensure_available()
        cleaned = _validate_id_sequence(product_ids)
        return {pid: copy.deepcopy(self._quarantined_by_pid[pid]) for pid in cleaned if pid in self._quarantined_by_pid}

    def count_active_series(self) -> int:
        self._ensure_available()
        return len(self._active_by_pid)

    def count_quarantined_series(self) -> int:
        self._ensure_available()
        return len(self._quarantined_by_pid)
