"""Consume the collector's local, synthetic Stage 5B lookup contract."""

from concurrent.futures import Future, TimeoutError
from datetime import timedelta
from importlib import import_module
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory
from threading import BoundedSemaphore, Event, Thread
from time import monotonic

from backend.integration.contracts import parse_json, read_json, utc_stamp


PACKAGE = "_techwisee_local_collector"
REFRESH_STATES = {"idle", "disabled", "queued", "joined", "waiting", "queue_full", "timeout", "cooldown",
                  "source_request_limit", "permission_denied", "refreshed", "cache_filled", "stopped", "rate_limited"}
UNAVAILABLE = {"no_eligible_source", "no_cached_price", "out_of_stock", "expired_evidence", "future_observation",
               "permission_denied", "queue_full", "timeout", "refresh_wait_timeout", "cache_corrupt", "cache_busy",
               "source_unavailable", "source_request_limit", "cooldown", "rate_limited", "malformed_response"}


def unavailable(reason):
    return {"schema_version": 1, "synthetic": True, "price": None, "reference_price": None,
            "currency": "INR", "availability": "unavailable", "last_checked_at": None, "freshness": "unavailable",
            "refresh": reason if reason in REFRESH_STATES else "disabled", "verification": "unverified",
            "price_movement": "insufficient_history", "purchase_link": None, "strict_budget_eligible": False,
            "provisional": False, "unavailable_reason": reason}


def project(raw, listing, now, *, allow_history=False):
    key = {"configuration_id": listing.configuration_id, "retailer": listing.host, "seller": listing.seller,
           "listing_id": listing.listing_id, "market": "IN", "currency": "INR"}
    def result(reason):
        return {**unavailable(reason), **key, "retailer_id": listing.retailer_id, "seller_id": listing.seller_id}
    if (not isinstance(raw, dict) or type(raw.get("schema_version")) is not int or raw["schema_version"] != 1
            or raw.get("synthetic") is not True or any(raw.get(field) != value for field, value in key.items())):
        return result("malformed_response")
    reason = raw.get("unavailable_reason")
    if reason is not None and (not isinstance(reason, str) or reason not in UNAVAILABLE):
        return result("provider_unavailable")
    if reason and reason != "out_of_stock":
        payload = result(reason)
        if reason == "expired_evidence":
            payload["freshness"] = "expired"
        return payload
    if raw.get("freshness") not in ("fresh", "stale_usable", "expired"):
        return result("malformed_response")
    try:
        checked = utc_stamp(raw.get("last_checked_at"))
    except (ValueError, OverflowError):
        return result("malformed_response")
    age = now - checked
    if age < timedelta(0):
        return result("future_observation")
    if age > timedelta(hours=48) or raw["freshness"] == "expired":
        return {**result("expired_evidence"), "freshness": "expired", "last_checked_at": checked.isoformat()}
    stale = age >= timedelta(hours=12) or raw["freshness"] == "stale_usable"
    stock = raw.get("availability")
    verification = raw.get("verification")
    if stock not in ("in_stock", "out_of_stock") or verification != "synthetic_preview":
        return result("unverified")
    price = raw.get("price") if stock == "in_stock" else None
    if stock == "in_stock" and (not isinstance(price, str) or
            re.fullmatch(r"(?:0|[1-9][0-9]{0,9})\.[0-9]{2}", price) is None or price == "0.00" or reason):
        return result("ambiguous_price")
    movement = raw.get("price_movement")
    refresh = raw.get("refresh")
    return {**result("out_of_stock" if stock == "out_of_stock" else None), "price": price,
            "availability": stock, "last_checked_at": checked.isoformat(),
            "freshness": "stale_usable" if stale else "fresh", "provisional": bool(stale and price is not None),
            "refresh": refresh if isinstance(refresh, str) and refresh in REFRESH_STATES else "disabled", "verification": verification,
            "price_movement": movement if (allow_history and price is not None and movement in
                                           ("increased", "decreased", "unchanged")) else "insufficient_history"}


class LocalCollector:
    """Lazy bridge to a configured collector tree and a temporary synthetic SQLite cache."""

    def __init__(self, root, clock):
        self.root = Path(root).resolve() if root else None
        self.clock = clock
        self.service = self.storage = self.key_type = self.offer_type = None

    def _open(self):
        if self.root is None:
            raise ValueError("Collector root is unavailable")
        package = self.root / "collector"
        init = package / "__init__.py"
        if not init.is_file():
            raise ImportError("Local collector package is unavailable")
        existing = sys.modules.get(PACKAGE)
        if existing is not None and Path(existing.__file__).resolve() != init.resolve():
            raise ValueError("Collector root differs from the one loaded by this process")
        if existing is None:
            spec = spec_from_file_location(PACKAGE, init, submodule_search_locations=[str(package)])
            module = module_from_spec(spec)
            sys.modules[PACKAGE] = module
            try:
                spec.loader.exec_module(module)
            except BaseException:
                sys.modules.pop(PACKAGE, None)
                raise
        cache = import_module(f"{PACKAGE}.price_cache")
        policy = import_module(f"{PACKAGE}.price_cache_policy")
        service = import_module(f"{PACKAGE}.price_service")
        self.key_type = policy.CacheKey
        self.offer_type = import_module(f"{PACKAGE}.price_policy").OfferKey
        fixture_path = self.root / "output/stage5a/price_collection_results.json"
        limit = 4 * 1024 * 1024
        with fixture_path.open("rb") as stream:
            replay = parse_json(stream.read(limit + 1), limit)
        grants = self.root / "tests/fixtures/stage5a/permissions.json"
        authority = policy.CacheAuthority(lambda: read_json(grants), synthetic=True)
        storage = TemporaryDirectory(prefix="techwisee-price-preview-")
        try:
            database = cache.PriceCache.initialize(Path(storage.name) / "prices.sqlite", synthetic=True)
            backend = service.PriceService(database, authority, clock=self.clock)
            for observation in policy.stage5a_observations(replay):
                if observation.checked_at <= self.clock() < observation.retain_until:
                    try:
                        backend.seed_fixture(observation)
                    except cache.CacheError as error:
                        if error.code != "retention_denied":
                            raise
        except BaseException:
            storage.cleanup()
            raise
        self.service, self.storage = backend, storage

    def lookup(self, listing, context):
        if self.service is None:
            self._open()
        key = self.key_type(self.offer_type(listing.configuration_id, listing.url, listing.seller, listing.listing_id),
                            "IN", "INR")
        return self.service.lookup(key, context=context)

    def close(self):
        if self.service is not None:
            self.service.close()
            self.storage.cleanup()
            self.service = self.storage = None


class BoundedProvider:
    """One admitted daemon batch per app instance, with a single caller deadline."""

    def __init__(self, provider, seconds=0.7):
        if not 0 < seconds <= 1.0:
            raise ValueError("Invalid synthetic lookup deadline")
        self.provider = provider
        self.seconds = seconds
        self.busy = BoundedSemaphore(1)
        self.closed = Event()
        self.finalized = False

    def _finalize(self):
        if not self.finalized:
            self.provider.close()
            self.finalized = True

    def lookup(self, listings, context):
        if self.closed.is_set():
            return {}, "provider_unavailable"
        keys = tuple(dict.fromkeys(listings))
        if not keys:
            return {}, "unresolved_mapping"
        if len(keys) > 5:
            raise ValueError("Price preview supports at most five listing keys")
        if not self.busy.acquire(blocking=False):
            return {}, "queue_full"
        deadline = monotonic() + self.seconds
        future = Future()

        def work():
            output = {}
            try:
                for key in keys:
                    if self.closed.is_set() or monotonic() >= deadline:
                        break
                    try:
                        output[key] = self.provider.lookup(key, context)
                    except Exception:
                        output[key] = None
                future.set_result(output)
            finally:
                try:
                    if self.closed.is_set():
                        self._finalize()
                finally:
                    self.busy.release()

        thread = Thread(target=work, daemon=True, name="techwisee-collector-preview")
        try:
            thread.start()
        except BaseException:
            self.busy.release()
            raise
        try:
            values = future.result(timeout=max(0, deadline - monotonic()))
            if monotonic() >= deadline:
                return {}, "timeout"
            return values, "timeout" if len(values) != len(keys) else "provider_unavailable"
        except TimeoutError:
            return {}, "timeout"

    def close(self):
        self.closed.set()
        if not self.busy.acquire(timeout=self.seconds):
            return False
        try:
            self._finalize()
            return True
        finally:
            self.busy.release()
