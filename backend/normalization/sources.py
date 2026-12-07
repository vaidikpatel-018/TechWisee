"""Source policy and evidence contract for local catalogue validation."""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Iterable, Mapping, Protocol
from urllib.parse import urlsplit


PERMISSION_USES = (
    "retrieval", "local_storage", "normalization", "public_display",
    "redistribution", "media", "machine_learning",
)


def _required_text(value: str, label: str) -> None:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label} must be non-empty text")


def _public_url(value: str) -> None:
    _required_text(value, "source URL")
    url = urlsplit(value)
    if url.scheme != "https" or not url.hostname or url.username or url.password:
        raise ValueError("Source URLs must be HTTPS URLs without embedded credentials")


def _timestamp(value: str, label: str) -> datetime:
    _required_text(value, label)
    stamp = datetime.fromisoformat(value)
    if stamp.utcoffset() is None:
        raise ValueError(f"{label} must include a time zone")
    return stamp


@dataclass(frozen=True)
class PermissionDecision:
    status: str
    evidence_url: str
    rationale: str

    def __post_init__(self) -> None:
        if self.status not in {"allowed", "denied", "uncertain", "not_assessed"}:
            raise ValueError("Unknown permission decision")
        _public_url(self.evidence_url)
        _required_text(self.rationale, "permission rationale")


@dataclass(frozen=True)
class SourcePolicy:
    source_id: str
    licence: str
    allowed_operations: frozenset[str]
    attribution: str
    policy_reference: str
    kind: str = "reference"
    upstream_reviewed: bool = False
    permissions: Mapping[str, PermissionDecision] = field(default_factory=dict)

    def __post_init__(self) -> None:
        for label in ("source_id", "licence", "attribution", "policy_reference"):
            _required_text(getattr(self, label), label)
        if not isinstance(self.allowed_operations, frozenset) or not self.allowed_operations <= {"inspect", "normalize", "publish"}:
            raise ValueError("Allowed operations must be drawn from inspect, normalize and publish")
        if self.kind not in {"oem", "authorized_feed", "reference"}:
            raise ValueError("Unknown source kind")
        if type(self.upstream_reviewed) is not bool:
            raise ValueError("upstream_reviewed must be a boolean")
        if not isinstance(self.permissions, Mapping) or any(
            use not in PERMISSION_USES or not isinstance(decision, PermissionDecision)
            for use, decision in self.permissions.items()
        ):
            raise ValueError("Invalid source permission decisions")

    def permits(self, use: str) -> bool:
        if self.permissions:
            decision = self.permissions.get(use)
            return decision is not None and decision.status == "allowed"
        operation = {"local_storage": "normalize", "normalization": "normalize", "public_display": "publish"}.get(use)
        return operation in self.allowed_operations and (use != "public_display" or self.upstream_reviewed)

    def can_normalize(self) -> bool:
        return "inspect" in self.allowed_operations and all(
            self.permits(use) for use in ("local_storage", "normalization")
        )


@dataclass(frozen=True)
class FieldEvidence:
    source_url: str
    locator: str
    scope: str
    verified_at: str | None = None

    def __post_init__(self) -> None:
        _public_url(self.source_url)
        _required_text(self.locator, "evidence locator")
        if self.scope not in {"family", "configuration", "exact_variant", "component"}:
            raise ValueError("Unknown evidence scope")
        if self.verified_at is not None:
            _timestamp(self.verified_at, "verification timestamp")


@dataclass(frozen=True)
class ConfigurationReview:
    """An explicit review of the link between the model, market and configuration."""

    regional_differences_resolved: bool
    rationale: str
    evidence: FieldEvidence
    material_fields: tuple[str, ...] = ()
    applicable_fields: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if type(self.regional_differences_resolved) is not bool:
            raise ValueError("Regional review must have a boolean outcome")
        _required_text(self.rationale, "regional review rationale")
        if not isinstance(self.evidence, FieldEvidence) or self.evidence.scope not in {"configuration", "exact_variant"} or not self.evidence.verified_at:
            raise ValueError("Regional review requires checked configuration evidence")
        for fields in (self.material_fields, self.applicable_fields):
            if not isinstance(fields, tuple) or any(not isinstance(name, str) or not name for name in fields):
                raise ValueError("Review fields must be field names")


@dataclass(frozen=True)
class RetailListingEvidence:
    """One retailer, seller, listing and condition with comparable INR observations."""

    retailer: str
    listing_id: str
    seller: str
    item_condition: str
    identifier_field: str
    identifier: str
    evidence: FieldEvidence
    observed_inr: Mapping[str, int] = field(default_factory=dict)

    def __post_init__(self) -> None:
        for label in ("retailer", "listing_id", "seller", "item_condition", "identifier"):
            _required_text(getattr(self, label), label)
        if self.identifier_field not in {"mpn", "gtin"}:
            raise ValueError("Retail listing requires a retail identifier")
        if not isinstance(self.evidence, FieldEvidence) or self.evidence.scope != "exact_variant" or not self.evidence.verified_at:
            raise ValueError("Retail listing requires checked exact listing evidence")
        if not isinstance(self.observed_inr, Mapping):
            raise ValueError("Price observations must map timestamps to INR amounts")
        stamps = [_timestamp(stamp, "price observation timestamp") for stamp in self.observed_inr]
        if len(set(stamps)) != len(stamps) or any(type(price) is not int or price <= 0 for price in self.observed_inr.values()):
            raise ValueError("Price observations must have distinct timestamps and positive INR amounts")


@dataclass(frozen=True)
class RawProductRecord:
    external_record_key: str
    revision: str
    retrieved_at: str
    source_url: str
    fields: Mapping[str, object]
    evidence: Mapping[str, FieldEvidence] = field(default_factory=dict)
    configuration_review: ConfigurationReview | None = None
    retail_listing: RetailListingEvidence | None = None

    def __post_init__(self) -> None:
        _required_text(self.external_record_key, "external record key")
        _required_text(self.revision, "revision")
        retrieved = _timestamp(self.retrieved_at, "retrieval timestamp")
        _public_url(self.source_url)
        if not isinstance(self.fields, Mapping) or any(not isinstance(key, str) for key in self.fields):
            raise ValueError("Record fields must be an object with text keys")
        if not isinstance(self.evidence, Mapping):
            raise ValueError("Record evidence must be an object")
        for key, evidence in self.evidence.items():
            if key not in self.fields or not isinstance(evidence, FieldEvidence):
                raise ValueError("Evidence must refer to a supplied field")
            if evidence.verified_at and _timestamp(evidence.verified_at, "verification timestamp") > retrieved:
                raise ValueError("Verification timestamp cannot follow retrieval timestamp")
        for item, expected in ((self.configuration_review, ConfigurationReview), (self.retail_listing, RetailListingEvidence)):
            if item is not None and (
                not isinstance(item, expected) or _timestamp(item.evidence.verified_at, "verification timestamp") > retrieved
            ):
                raise ValueError("Review evidence must be checked by retrieval time")
        if self.retail_listing and any(
            _timestamp(stamp, "price observation timestamp") > _timestamp(self.retail_listing.evidence.verified_at, "listing verification timestamp")
            for stamp in self.retail_listing.observed_inr
        ):
            raise ValueError("Price observations must precede or coincide with listing verification")


class ProductSourceAdapter(Protocol):
    """Supply raw records and the reviewed policy governing their use."""

    @property
    def policy(self) -> SourcePolicy: ...

    def records(self) -> Iterable[RawProductRecord]: ...
