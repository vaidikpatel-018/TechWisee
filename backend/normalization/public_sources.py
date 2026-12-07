"""Bounded, replayable adapters for public hardware evidence."""

import json
import re
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

import yaml

from backend.normalization.sources import FieldEvidence, PermissionDecision, RawProductRecord, SourcePolicy


LIMIT = 50
MAX_RESPONSE = 196_608
LINEAGE = "https://github.com/LineageOS/lineage_wiki"
WIKI = "https://www.wikidata.org"
GPU = "https://github.com/DarkStark9000/gpu-specs"
GPU_REVISION = "v0.1.0"
GPU_RAW = f"https://raw.githubusercontent.com/DarkStark9000/gpu-specs/{GPU_REVISION}/data/gpus.json"
TECH = "https://github.com/GetTechAPI/TechAPI"
USER_AGENT = "TechWisee-Catalogue-Pilot/1.0 (+https://github.com/vaidikpatel-018/TechWisee)"
HOSTS = {"www.wikidata.org", "raw.githubusercontent.com", "gettechapi.github.io"}


class RetrievalError(ValueError):
    """Sanitized external request failure."""


def _allowed_endpoint(url, hosts=HOSTS):
    target = urlsplit(url)
    return target.scheme == "https" and target.netloc in hosts


class _PublicRedirectHandler(HTTPRedirectHandler):
    max_redirections = 3

    def __init__(self, hosts=HOSTS):
        self.hosts = hosts

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not _allowed_endpoint(newurl, self.hosts):
            raise RetrievalError("Unexpected public-source redirect")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _delay(value):
    if value:
        try:
            return max(0.0, float(value))
        except ValueError:
            try:
                return max(0.0, (parsedate_to_datetime(value) - datetime.now(timezone.utc)).total_seconds())
            except (TypeError, ValueError, OverflowError):
                pass
    return 2.0


def fetch(url, *, byte_range=None, opener=None, sleep=time.sleep, hosts=HOSTS):
    """Read an allowlisted API or an explicitly bounded byte range."""
    if not _allowed_endpoint(url, hosts):
        raise RetrievalError("Unsupported public-source endpoint")
    if opener is None:
        opener = build_opener(_PublicRedirectHandler(hosts)).open
    headers = {"User-Agent": USER_AGENT, "Accept-Encoding": "identity"}
    size = MAX_RESPONSE
    if byte_range is not None:
        start, end = byte_range
        size = end - start + 1
        if not 0 <= start <= end or size > MAX_RESPONSE:
            raise RetrievalError("Invalid byte range")
        headers["Range"] = f"bytes={start}-{end}"
    for attempt in range(2):
        try:
            with opener(Request(url, headers=headers), timeout=12) as response:
                if not _allowed_endpoint(response.geturl(), hosts):
                    raise RetrievalError("Unexpected public-source redirect")
                if byte_range is not None:
                    expected = f"bytes {start}-{end}/"
                    if response.status != 206 or not response.headers.get("Content-Range", "").startswith(expected):
                        raise RetrievalError("Endpoint did not honor the byte range")
                payload = response.read(size + 1)
                if len(payload) > size or (byte_range is not None and len(payload) != size):
                    raise RetrievalError("Response exceeded the limit or returned an incomplete range")
                return payload
        except HTTPError as exc:
            status, delay = exc.code, _delay(exc.headers.get("Retry-After") if exc.headers else None)
            exc.close()
            if attempt == 0 and status in {429, 503} and delay <= 10:
                sleep(delay)
                continue
            raise RetrievalError(f"Public source HTTP {status}") from exc
        except (OSError, URLError) as exc:
            raise RetrievalError("Public source request failed") from exc
    raise AssertionError("Unreachable")


def _policy(source, licence, url, attribution, *, display=True):
    allowed = {
        "retrieval": "Bounded official API or pinned public records",
        "local_storage": "Cache only the structured data used in this pilot",
        "normalization": "Normalize factual fields with source attribution",
    }
    if display:
        allowed.update(public_display="Structured facts subject to the data licence",
                       redistribution="Subject to attribution and applicable share-alike")
    decisions = {use: PermissionDecision("allowed", url, why) for use, why in allowed.items()}
    if not display:
        for use in ("public_display", "redistribution"):
            decisions[use] = PermissionDecision("uncertain", url, "Upstream clearance required per field")
    decisions["media"] = PermissionDecision("denied", url, "Media is outside this adapter's reviewed scope")
    return SourcePolicy(source, licence, frozenset({"inspect", "normalize"}), attribution, url,
                        upstream_reviewed=display, permissions=decisions)


@dataclass(frozen=True)
class Snapshot:
    key: str
    revision: str
    retrieved_at: str
    payload: object


def _key(value, pattern=r"[a-z0-9][a-z0-9_-]{0,119}"):
    if not isinstance(value, str) or not re.fullmatch(pattern, value):
        raise ValueError("Invalid public record key")
    return value


def _mapping(value):
    return value if isinstance(value, dict) else {}


def _array(value):
    return value if isinstance(value, list) else []


def _object(value):
    if not isinstance(value, dict) or any(not isinstance(key, str) for key in value):
        raise ValueError("Expected a source object")
    return value


def _load(payload, parser=json.loads):
    if isinstance(payload, (str, bytes)):
        try:
            payload = parser(payload)
        except (ValueError, yaml.YAMLError) as exc:
            raise ValueError("Malformed public-source document") from exc
    return _object(payload)


def _present(value):
    return type(value) in (str, int, float, bool) and (not isinstance(value, str) or bool(value.strip()))


def _fact(facts, name, value, locator):
    if _present(value):
        facts[name] = (value, locator)


def _record(snapshot, source_url, facts, *, metadata=None, citations=None):
    fields = {name: value for name, (value, _) in facts.items()}
    evidence = {name: FieldEvidence((citations or {}).get(name, source_url), locator, "family")
                for name, (_, locator) in facts.items()}
    # The existing dry run retains unmapped metadata separately from normalized specs.
    if metadata:
        fields["source_metadata"] = metadata
    return RawProductRecord(snapshot.key, snapshot.revision, snapshot.retrieved_at, source_url, fields, evidence)


def _capacity_options(value):
    if not isinstance(value, str):
        return []
    match = re.fullmatch(r"(\d+(?:\.\d+)?(?:\s*/\s*\d+(?:\.\d+)?)*)\s*(GB|TB)(?:\s+.*)?", value, re.I)
    if not match:
        return []
    amounts, unit = match.groups()
    gb = [float(amount) * (1000 if unit.upper() == "TB" else 1) for amount in amounts.split("/")]
    # A grouped label such as "256/512/1 TB" does not say which amounts use GB.
    return gb if all(0 < amount <= 4000 for amount in gb) else []


class _Adapter:
    def __init__(self, snapshots):
        self.snapshots = tuple(snapshots)
        if len(self.snapshots) > LIMIT:
            raise ValueError("Too many public-source records")

    def records(self):
        return (self.normalize(snapshot) for snapshot in self.snapshots)


class LineageOSAdapter(_Adapter):
    policy = _policy("lineageos", "CC-BY-SA-3.0", f"{LINEAGE}/blob/main/_includes/layout/footer.html",
                     "LineageOS Wiki contributors, CC BY-SA 3.0")

    @staticmethod
    def raw_url(key, revision):
        return f"https://raw.githubusercontent.com/LineageOS/lineage_wiki/{_key(revision, r'[0-9a-f]{40}')}/_data/devices/{_key(key)}.yml"

    @classmethod
    def capture(cls, key, revision, get=fetch):
        raw = get(cls.raw_url(key, revision)).decode("utf-8")
        data = _load(raw, yaml.safe_load)
        # Cache only reviewed factual keys. Device images and installation text are outside scope.
        keys = {"type", "vendor", "name", "codename", "models", "aliases", "soc", "gpu", "ram", "storage",
                "screen", "battery", "cameras", "release"}
        data = {key: value for key, value in data.items() if key in keys}
        if "release" in data:
            data["release"] = str(data["release"])
        return Snapshot(key, revision, _now(), data)

    @classmethod
    def normalize(cls, snapshot):
        key, rev = _key(snapshot.key), _key(snapshot.revision, r"[0-9a-f]{40}")
        data = _load(snapshot.payload, yaml.safe_load)
        if data.get("type") != "phone" or data.get("codename") != key:
            raise ValueError("LineageOS record does not identify a supported phone")
        url = f"{LINEAGE}/blob/{rev}/_data/devices/{key}.yml"
        facts = {"category": ("smartphones", "type")}
        for field, name in {"brand": "vendor", "model": "name", "product_family": "name",
                            "processor": "soc", "gpu": "gpu"}.items():
            _fact(facts, field, data.get(name), name)
        screen, battery = _mapping(data.get("screen")), _mapping(data.get("battery"))
        for field, name in {"display_size_in": "size", "refresh_hz": "refresh_rate",
                            "display_panel_or_finish": "technology", "resolution_label": "resolution"}.items():
            _fact(facts, field, screen.get(name), f"screen.{name}")
        _fact(facts, "battery_mah", battery.get("capacity"), "battery.capacity (mAh)")
        cameras = [item["info"] for item in _array(data.get("cameras"))
                   if isinstance(item, dict) and isinstance(item.get("info"), str)]
        if cameras:
            facts["camera_label"] = ("; ".join(cameras), "cameras[].info")
        if any(re.search(r"\b(?:telephoto|periscope)\b", camera, re.I) for camera in cameras):
            facts["has_telephoto"] = (True, "cameras[].info")
        options = {}
        for field, name in (("ram_gb", "ram"), ("storage_gb", "storage")):
            options[field] = _capacity_options(data.get(name))
            if len(options[field]) == 1:
                facts[field] = (options[field][0], name)
        for field, name, pattern in (("ram_type", "ram", r"\b(LPDDR\w*|DDR\w*)\b"),
                                     ("storage_type", "storage", r"\b(UFS\s*\d+(?:\.\d+)?)\b")):
            match = re.search(pattern, str(data.get(name, "")), re.I)
            if match:
                facts[field] = (match.group(), name)
        alias_list = [key, *_array(data.get("aliases"))]
        models = [value for value in _array(data.get("models")) if isinstance(value, str)]
        return _record(snapshot, url, facts, metadata={
            "aliases": [value for value in alias_list if isinstance(value, str)], "model_ids": models,
            "configuration_options": options, "release_date": str(data["release"]) if data.get("release") else None,
            "configuration_labels": {name: data[name] for name in ("ram", "storage") if isinstance(data.get(name), str)},
            "variant_binding": "family_only",
        })


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _snak(snak):
    return _mapping(_mapping(snak).get("datavalue")).get("value")


def _statement(statement):
    return {key: statement[key] for key in ("id", "rank", "mainsnak", "qualifiers", "references") if key in statement}


# Entity-valued facts retain their source IDs even when a checked label is unavailable.
WD_PROPERTIES = {
    "P31": "type", "P176": "manufacturer", "P1716": "brand", "P179": "series",
    "P1638": "codename", "P528": "catalogue_code", "P577": "release_date",
    "P880": "processor", "P527": "hardware_parts", "P13525": "ram_gb", "P2928": "storage_gb",
    "P13749": "display_size_in", "P12323": "ram_type", "P2067": "weight_g",
}
# Only units explicitly mapped to the schema are normalized. Binary capacities
# keep their original Wikidata unit in the statement evidence.
WD_UNITS = {
    "ram_gb": {"Q79738": 1, "Q79765": 1}, "storage_gb": {"Q79738": 1},
    "display_size_in": {"Q218593": 1, "Q174728": 1 / 2.54},
    "weight_g": {"Q41803": 1, "Q11570": 1000},
}


def _wd_value(field, value, labels):
    if isinstance(value, dict):
        if "id" in value:
            return labels.get(value["id"])
        if "text" in value:
            return value["text"]
        if "amount" in value:
            factor = WD_UNITS.get(field, {}).get(str(value.get("unit", "")).rsplit("/", 1)[-1])
            return round(float(value["amount"]) * factor, 4) if factor is not None else None
    return value if isinstance(value, str) else None


def _wd_label(entity):
    labels = _mapping(entity.get("labels"))
    return _mapping(labels.get("en") or labels.get("mul")).get("value")


class WikidataAdapter(_Adapter):
    policy = _policy("wikidata", "CC0-1.0", f"{WIKI}/wiki/Wikidata:Licensing", "Wikidata structured data, CC0")

    @classmethod
    def capture(cls, key, labels=(), get=fetch):
        identifiers = [_key(item, r"Q[1-9]\d{0,10}") for item in dict.fromkeys([key, *labels])]
        if len(identifiers) > 8:
            raise ValueError("Too many Wikidata relationship labels")
        url = f"{WIKI}/wiki/Special:EntityData/{key}.json"
        entity = _mapping(_mapping(_load(get(url)).get("entities")).get(key))
        revision = entity.get("lastrevid")
        if not revision or entity.get("id") != key:
            raise RetrievalError("Wikidata did not return the requested entity revision")
        claims = _mapping(entity.get("claims"))
        entity["claims"] = {prop: claims[prop] for prop in WD_PROPERTIES if prop in claims}
        related, unavailable = {}, []
        for identifier in identifiers[1:]:
            label_url = f"{WIKI}/w/rest.php/wikibase/v1/entities/items/{identifier}/labels"
            try:
                label_map = _load(get(label_url))
            except RetrievalError:
                unavailable.append(identifier)
                continue
            label = label_map.get("en") or label_map.get("mul")
            if isinstance(label, str):
                related[identifier] = label
        return Snapshot(key, str(revision), _now(), {
            "entity": entity, "related_labels": related, "unavailable_labels": unavailable,
        })

    @classmethod
    def normalize(cls, snapshot):
        key = _key(snapshot.key, r"Q[1-9]\d{0,10}")
        _key(snapshot.revision, r"[1-9]\d{0,17}")
        data = _load(snapshot.payload)
        entity = _object(data.get("entity"))
        if entity.get("id") != key or str(entity.get("lastrevid")) != snapshot.revision:
            raise ValueError("Wikidata record ID or revision does not match")
        claims, labels = _mapping(entity.get("claims")), _mapping(data.get("related_labels"))
        url = f"{WIKI}/wiki/Special:EntityData/{key}.json?revision={snapshot.revision}"
        model = _wd_label(entity)
        statements, facts, values = {}, {}, {}
        label_key = "en" if "en" in _mapping(entity.get("labels")) else "mul"
        _fact(facts, "model", model, f"labels.{label_key}")
        _fact(facts, "product_family", model, f"labels.{label_key}")
        for prop, field in WD_PROPERTIES.items():
            entries = [_statement(item) for item in _array(claims.get(prop))
                       if isinstance(item, dict) and item.get("rank") != "deprecated"]
            if not entries:
                continue
            statements[field] = entries
            values[field] = [_snak(item.get("mainsnak")) for item in entries]
            # Qualifiers may restrict a claim to a variant, region or time.
            if len(entries) == 1 and not entries[0].get("qualifiers"):
                value = _wd_value(field, values[field][0], labels)
                if field in {"brand", "processor", *WD_UNITS, "ram_type"}:
                    _fact(facts, field, value, entries[0].get("id") or prop)
        # Q19723451 is smartphone model. Q22645 is smartphone.
        types = {item.get("id") for item in values.get("type", []) if isinstance(item, dict)}
        if types & {"Q19723451", "Q22645"}:
            facts["category"] = ("smartphones", "claims.P31")
        if types & {"Q3962"}:
            facts["category"] = ("laptops", "claims.P31")
        return _record(snapshot, url, facts, metadata={
            "entity_id": key, "statements": statements,
            "aliases": [item["value"] for item in _array(_mapping(entity.get("aliases")).get("en"))
                        if isinstance(item, dict) and isinstance(item.get("value"), str)],
            "codenames": [value for item in values.get("codename", [])
                          if isinstance(value := _wd_value("codename", item, labels), str)],
            "catalogue_codes": [item for item in values.get("catalogue_code", []) if isinstance(item, str)],
            "release_dates": [item for item in values.get("release_date", []) if isinstance(item, dict)],
            "relationships": {field: values[field] for field in
                              ("manufacturer", "brand", "series", "processor", "hardware_parts") if field in values},
            "relationship_labels": labels,
            "unavailable_relationship_labels": _array(data.get("unavailable_labels")),
        })


class GpuSpecsAdapter(_Adapter):
    policy = _policy("gpu-specs", "CC-BY-4.0", f"{GPU}/blob/{GPU_REVISION}/LICENSE-DATA",
                     "GPU specifications from gpu-specs by Debarshi Das, CC BY 4.0")

    @classmethod
    def capture(cls, key, record_range, source_range, get=fetch):
        _key(key)
        record_bytes = get(GPU_RAW, byte_range=record_range)
        source_bytes = get(GPU_RAW, byte_range=source_range)

        def extract(data, identifier):
            match = re.search(rb'(?m)^    \{\r?\n      "id": "' +
                              re.escape(identifier.encode("ascii")) + rb'",?\r?\n', data)
            if not match:
                raise RetrievalError(f"Pinned GPU range did not contain {identifier}")
            try:
                value, _ = json.JSONDecoder().raw_decode(data[match.start() + 4:].decode("utf-8", errors="replace"))
            except ValueError as exc:
                raise RetrievalError("Pinned GPU range cut off the selected record") from exc
            return value

        row = extract(record_bytes, key)
        parts = [row.get(name) for name in ("name", "formFactor", "architecture", "maxPowerW")]
        parts.extend(_mapping(row.get("memory")).get(name) for name in ("capacity", "type", "bandwidth"))
        cited = {part["source"] for part in parts if isinstance(part, dict) and "source" in part}
        sources = [extract(source_bytes, identifier) for identifier in sorted(cited)]
        return Snapshot(key, GPU_REVISION, _now(), {"gpu": row, "sources": sources})

    @classmethod
    def normalize(cls, snapshot):
        _key(snapshot.key)
        data = _load(snapshot.payload)
        if snapshot.revision != GPU_REVISION:
            raise ValueError("GPU snapshot revision must match the reviewed release")
        row = _object(data.get("gpu"))
        if row.get("id") != snapshot.key:
            raise ValueError("GPU ID does not match the selected record")
        url = f"{GPU}/blob/{GPU_REVISION}/data/gpus.json"
        memory = _mapping(row.get("memory"))
        facts, citations = {"component_type": ("gpu", "id")}, {}
        _fact(facts, "manufacturer", row.get("vendor"), "vendor")
        _fact(facts, "segment", row.get("segment"), "segment")
        sources = {item["id"]: item for item in _array(data.get("sources")) if isinstance(item, dict) and "id" in item}
        for name, obj, key in (
            ("name", row, "name"), ("architecture", row, "architecture"), ("form_factor", row, "formFactor"),
            ("gpu_vram_gb", memory, "capacity"), ("gpu_vram_type", memory, "type"),
            ("gpu_bandwidth_gb_s", memory, "bandwidth"), ("gpu_power_upper_w", row, "maxPowerW"),
        ):
            observation = _mapping(obj.get(key))
            source = sources.get(observation.get("source"))
            if source and _present(observation.get("value")):
                field_url = source.get("url")
                if isinstance(field_url, str) and field_url.startswith("https://"):
                    locator = key if obj is row else f"memory.{key}"
                    facts[name] = (observation["value"], f"{snapshot.key}.{locator} ({source['id']})")
                    citations[name] = field_url
                    if name == "gpu_power_upper_w" and "laptop" in str(row.get("segment") or ""):
                        match = re.search(r"(\d+)\s*[-–]\s*(\d+)\s*W\b", str(observation.get("quote", "")))
                        if match and int(match[2]) == observation["value"] and int(match[1]) <= int(match[2]):
                            facts["gpu_power_lower_w"] = (int(match[1]), facts[name][1])
                            citations["gpu_power_lower_w"] = field_url
        return _record(snapshot, url, facts, citations=citations,
                       metadata={"power_scope": "gpu_subsystem", "citation_ids": sorted(sources)})


TECH_FIELDS = frozenset({"processor", "gpu", "ram_gb", "storage_gb", "display_size_in",
                        "refresh_hz", "display_panel_or_finish", "battery_wh", "battery_mah"})


class TechApiAdapter(_Adapter):
    policy = _policy("techapi", "CC-BY-SA-4.0", f"{TECH}/blob/main/data/LICENSE.md",
                     f"Data from TechAPI ({TECH}), CC BY-SA 4.0", display=False)

    @staticmethod
    def raw_url(key, revision):
        parts = key.split("/")
        if len(parts) < 4 or parts[0] not in {"laptop", "smartphone"}:
            raise ValueError("Select one TechAPI laptop or phone record")
        path = "/".join(_key(part, r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,119}") for part in parts)
        return f"https://raw.githubusercontent.com/GetTechAPI/TechAPI/{_key(revision, r'[0-9a-f]{40}')}/data/{path}.json"

    @classmethod
    def capture(cls, key, revision, cleared=None, get=fetch):
        data = _load(get(cls.raw_url(key, revision)))
        return Snapshot(key, revision, _now(), cls._reviewed(data, cleared or {}))

    @classmethod
    def _reviewed(cls, data, cleared):
        upstream = [url for url in _array(data.get("source_urls"))
                    if isinstance(url, str) and url.startswith("https://")]
        unresolved = any("phonedb" in (urlsplit(url).hostname or "").casefold() for url in upstream)
        observations = {}
        for field, review in _object(cleared).items():
            if field not in TECH_FIELDS or not isinstance(review, dict):
                raise ValueError("Unknown TechAPI field clearance")
            source = review.get("upstream_url")
            path = review.get("path")
            rationale = review.get("rationale")
            review_url = review.get("review_url")
            if (unresolved or source not in upstream or not isinstance(path, str) or
                    not isinstance(rationale, str) or not rationale.strip() or
                    not isinstance(review_url, str) or not review_url.startswith("https://")):
                continue
            value = data
            for part in path.split("."):
                value = _mapping(value).get(part)
            if _present(value):
                observations[field] = {"value": value, "path": path, "upstream_url": source,
                                       "review_url": review_url, "rationale": rationale}
        return {
            "discovery": {field: data[field] for field in ("brand", "manufacturer", "model", "name")
                          if not unresolved and isinstance(data.get(field), str)},
            "upstream_urls": [url for url in upstream if "phonedb" not in (urlsplit(url).hostname or "").casefold()],
            "excluded_unresolved_upstream": unresolved,
            "cleared_observations": observations,
        }

    @classmethod
    def normalize(cls, snapshot):
        url = cls.raw_url(snapshot.key, snapshot.revision)
        data = _load(snapshot.payload)
        discovery, facts, citations = _object(data.get("discovery")), {}, {}
        category = {"laptop": "laptops", "smartphone": "smartphones"}[snapshot.key.split("/")[0]]
        facts["category"] = (category, "record path")
        for name, value in {"brand": discovery.get("brand") or discovery.get("manufacturer"),
                            "model": discovery.get("model") or discovery.get("name")}.items():
            _fact(facts, name, value, name)
        reviews = {} if data.get("excluded_unresolved_upstream") else _object(data.get("cleared_observations"))
        for field, item in reviews.items():
            item = _object(item)
            cite = item.get("upstream_url")
            if (field not in TECH_FIELDS or cite not in _array(data.get("upstream_urls")) or
                    not cite.startswith("https://") or "phonedb" in (urlsplit(cite).hostname or "").casefold() or
                    not item.get("rationale") or not str(item.get("review_url", "")).startswith("https://")):
                raise ValueError("TechAPI replay field is missing valid clearance")
            _fact(facts, field, item.get("value"), item["path"])
            citations[field] = cite
        return _record(snapshot, url, facts, metadata={**data, "discovery_only": not bool(reviews)}, citations=citations)


ADAPTERS = {"lineageos": LineageOSAdapter, "wikidata": WikidataAdapter, "gpu-specs": GpuSpecsAdapter,
            "techapi": TechApiAdapter}
