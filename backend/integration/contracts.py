"""Small, dependency-free primitives used by the private exchange and preview."""

from datetime import datetime, timezone
import json
import re
from urllib.parse import urlsplit


LIMIT = 512 * 1024
HEX_DIGEST = re.compile(r"[a-f0-9]{64}")


def utc_stamp(value):
    if not isinstance(value, str) or len(value) > 40:
        raise ValueError("Expected a timezone-aware timestamp")
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.utcoffset() is None:
        raise ValueError("Expected a timezone-aware timestamp")
    return parsed.astimezone(timezone.utc)


def text(value, *, max_length=160):
    if not isinstance(value, str) or not 0 < len(value) <= max_length or value != value.strip() or any(
        ord(char) < 32 for char in value
    ):
        raise ValueError("Expected bounded text")
    return value


def fixture_url(value):
    value = text(value, max_length=2048)
    parsed = urlsplit(value)
    if (parsed.scheme != "https" or not (parsed.hostname or "").endswith(".test") or parsed.hostname != parsed.netloc
            or not parsed.path.startswith("/") or parsed.fragment or re.search(r"[\s\\]", value)):
        raise ValueError("Only explicit synthetic HTTPS fixture URLs are accepted")
    return value


def unique_keys(pairs):
    result = {}
    for name, value in pairs:
        if name in result:
            raise ValueError("Duplicate JSON key")
        result[name] = value
    return result


def invalid_number(value):
    raise ValueError("Non-finite JSON number")


def parse_json(data, limit=LIMIT):
    if len(data) > limit:
        raise ValueError("Input exceeds its size bound")
    return json.loads(data.decode("utf-8-sig"), object_pairs_hook=unique_keys, parse_constant=invalid_number)


def read_json(path):
    with path.open("rb") as handle:
        return parse_json(handle.read(LIMIT + 1))


def require_fields(value, expected):
    if not isinstance(value, dict) or set(value) != set(expected.split()):
        raise ValueError("Unexpected contract fields")
