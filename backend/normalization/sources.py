"""Source policy and evidence contract for local catalogue validation."""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Iterable, Mapping, Protocol
from urllib.parse import urlsplit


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
class SourcePolicy:
    source_id: str
    licence: str
    allowed_operations: frozenset[str]
    attribution: str
    policy_reference: str
    kind: str = "reference"
    upstream_reviewed: bool = False

    def __post_init__(self) -> None:
        for label in ("source_id", "licence", "attribution", "policy_reference"):
            _required_text(getattr(self, label), label)
        if not isinstance(self.allowed_operations, frozenset) or not self.allowed_operations <= {"inspect", "normalize", "publish"}:
            raise ValueError("Allowed operations must be drawn from inspect, normalize and publish")
        if self.kind not in {"oem", "authorized_feed", "reference"}:
            raise ValueError("Unknown source kind")
        if type(self.upstream_reviewed) is not bool:
            raise ValueError("upstream_reviewed must be a boolean")


@dataclass(frozen=True)
class FieldEvidence:
    source_url: str
    locator: str
    scope: str
    verified_at: str | None = None

    def __post_init__(self) -> None:
        _public_url(self.source_url)
        _required_text(self.locator, "evidence locator")
        if self.scope not in {"family", "configuration", "exact_variant"}:
            raise ValueError("Unknown evidence scope")
        if self.verified_at is not None:
            _timestamp(self.verified_at, "verification timestamp")


@dataclass(frozen=True)
class RawProductRecord:
    external_record_key: str
    revision: str
    retrieved_at: str
    source_url: str
    fields: Mapping[str, object]
    evidence: Mapping[str, FieldEvidence] = field(default_factory=dict)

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


class ProductSourceAdapter(Protocol):
    """Supply raw records and the reviewed policy governing their use."""

    @property
    def policy(self) -> SourcePolicy: ...

    def records(self) -> Iterable[RawProductRecord]: ...
