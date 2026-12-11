"""
Deterministic field-level normalization parsers for TechWisee (Phase 2.1 — Step 2A).

Explicit unit & modeling conventions:
- Storage capacity: commercially advertised `1 TB = 1000 GB` (decimal SI convention).
  Never assumes `1 TB = 1024 GB`; preserves `advertised_tb` alongside decimal GB.
- Display diagonal size: `1 inch = 2.54 cm` exact international inch.
  Centimeter inputs convert to inches rounded to 2 decimal places while keeping `display_size_cm`.
- Battery capacity: strictly separates `battery_wh` (float Wh) and `battery_mah` (int mAh).
  Never converts between Wh and mAh without nominal pack voltage.
- Missing vs. invalid: empty/blank values return `status="missing"`; malformed strings
  (e.g. `16''1`) return `status="invalid"` with `None` normalized value—never guessed.
- Raw inputs are always preserved alongside normalized outputs for auditability.
"""

from datetime import date, datetime, timedelta
import re
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse


CURRENCY_DEFAULT = "INR"
DECIMAL_GB_PER_TB = 1000
CM_PER_INCH = 2.54
MM_PER_INCH = 25.4
_EXCEL_EPOCH = date(1899, 12, 30)


BRAND_ALIASES: Dict[str, str] = {
    "apple": "Apple",
    "asus": "ASUS",
    "acer": "Acer",
    "lenovo": "Lenovo",
    "hp": "HP",
    "hewlett-packard": "HP",
    "dell": "Dell",
    "framework": "Framework",
    "samsung": "Samsung",
    "oneplus": "OnePlus",
    "one plus": "OnePlus",
    "google": "Google",
    "nothing": "Nothing",
    "xiaomi": "Xiaomi",
    "lg": "LG",
    "sony": "Sony",
    "tcl": "TCL",
    "hisense": "Hisense",
    "benq": "BenQ",
    "gigabyte": "Gigabyte",
    "canon": "Canon",
    "fujifilm": "Fujifilm",
    "nikon": "Nikon",
    "panasonic": "Panasonic",
    "om system": "OM System",
    "bose": "Bose",
    "sennheiser": "Sennheiser",
    "audio-technica": "Audio-Technica",
    "beyerdynamic": "Beyerdynamic",
    "audeze": "Audeze",
    "bowers & wilkins": "Bowers & Wilkins",
    "shure": "Shure",
    "rode": "Rode",
    "elgato": "Elgato",
    "blue": "Blue",
    "fifine": "Fifine",
    "samson": "Samson",
    "keychron": "Keychron",
    "logitech": "Logitech",
    "razer": "Razer",
    "corsair": "Corsair",
    "wooting": "Wooting",
    "nuphy": "NuPhy",
    "hhkb": "HHKB",
    "pulsar": "Pulsar",
    "lamzu": "Lamzu",
    "edifier": "Edifier",
    "audioengine": "Audioengine",
    "yamaha": "Yamaha",
    "jbl": "JBL",
    "sonos": "Sonos",
    "marshall": "Marshall",
    "microsoft": "Microsoft",
    "valve": "Valve",
    "8bitdo": "8BitDo",
}


CATEGORY_ALIASES: Dict[str, str] = {
    "laptop": "laptops",
    "laptops": "laptops",
    "notebook": "laptops",
    "ultrabook": "laptops",
    "phone": "smartphones",
    "phones": "smartphones",
    "smartphone": "smartphones",
    "smartphones": "smartphones",
    "mobile": "smartphones",
    "tv": "televisions",
    "tvs": "televisions",
    "television": "televisions",
    "televisions": "televisions",
    "monitor": "monitors",
    "monitors": "monitors",
    "display": "monitors",
    "camera": "cameras",
    "cameras": "cameras",
    "headphone": "headphones",
    "headphones": "headphones",
    "earbud": "headphones",
    "earbuds": "headphones",
    "headphones & earbuds": "headphones",
    "mic": "microphones",
    "mics": "microphones",
    "microphone": "microphones",
    "microphones": "microphones",
    "keyboard": "keyboards",
    "keyboards": "keyboards",
    "mouse": "mice",
    "mice": "mice",
    "computer mouse": "mice",
    "computer mice": "mice",
    "speaker": "speakers",
    "speakers": "speakers",
    "tablet": "tablets",
    "tablets": "tablets",
    "gaming": "gaming",
    "gaming gear": "gaming",
    "gaming accessory": "gaming",
    "gaming accessories": "gaming",
}


MANUFACTURER_DOMAINS: Dict[str, str] = {
    "lenovo.com": "Lenovo",
    "acer.com": "Acer",
    "apple.com": "Apple",
    "hp.com": "HP",
    "asus.com": "ASUS",
    "dell.com": "Dell",
    "samsung.com": "Samsung",
    "oneplus.in": "OnePlus",
    "oneplus.com": "OnePlus",
    "google.com": "Google",
    "nothing.tech": "Nothing",
    "sony.co.in": "Sony",
    "sony.com": "Sony",
    "lg.com": "LG",
    "canon.co.in": "Canon",
    "keychron.in": "Keychron",
    "logitech.com": "Logitech",
    "razer.com": "Razer",
    "shure.com": "Shure",
    "rode.com": "Rode",
    "jbl.com": "JBL",
    "sonos.com": "Sonos",
}

RETAILER_DOMAINS: Dict[str, str] = {
    "amazon.in": "Amazon India",
    "flipkart.com": "Flipkart",
    "croma.com": "Croma",
    "reliancedigital.in": "Reliance Digital",
    "vijaysales.com": "Vijay Sales",
    "mdcomputers.in": "MDComputers",
    "vedantcomputers.com": "Vedant Computers",
    "headphonezone.in": "Headphone Zone",
    "tatacliq.com": "Tata CLiQ",
    "jiomart.com": "JioMart",
}


_UNKNOWN_PLACEHOLDER_TOKENS = frozenset({
    "na",
    "n/a",
    "none",
    "null",
    "unknown",
    "unreported",
    "tbd",
    "-",
    "--",
    "not available",
    "not specified",
})
_EXCEL_ERROR_RE = re.compile(r"^#[A-Z0-9/!]+(?:!|\?)?$")


def _clean_text(raw: Any) -> Optional[str]:
    if raw is None:
        return None
    s = re.sub(r"\s+", " ", str(raw)).strip()
    return s if s else None


def normalize_brand(raw: Any) -> Dict[str, Any]:
    cleaned = _clean_text(raw)
    if not cleaned:
        return {"value": None, "raw": raw, "status": "missing", "normalized": False}
    key = cleaned.lower()
    canonical = BRAND_ALIASES.get(key)
    if canonical is None:
        canonical = cleaned if any(ch.isupper() for ch in cleaned) else cleaned.title()
    return {
        "value": canonical,
        "raw": raw,
        "status": "present",
        "normalized": canonical != str(raw),
    }


def normalize_category(raw: Any) -> Dict[str, Any]:
    cleaned = _clean_text(raw)
    if not cleaned:
        return {"value": None, "raw": raw, "status": "missing", "normalized": False}
    key = re.sub(r"\s+", " ", cleaned.lower())
    canonical = CATEGORY_ALIASES.get(key)
    if not canonical:
        return {"value": None, "raw": raw, "status": "invalid", "normalized": False}
    return {
        "value": canonical,
        "raw": raw,
        "status": "present",
        "normalized": canonical != str(raw),
    }


def clean_processor_text(raw: Any) -> Dict[str, Any]:
    cleaned = _clean_text(raw)
    if not cleaned:
        return {"value": None, "raw": raw, "status": "missing"}
    if _EXCEL_ERROR_RE.match(cleaned):
        return {"value": None, "raw": raw, "status": "invalid"}
    if cleaned.lower() in _UNKNOWN_PLACEHOLDER_TOKENS:
        return {"value": None, "raw": raw, "status": "missing"}
    text = cleaned.replace("™", "").replace("®", "")
    text = re.sub(r"\s+", " ", text).strip()
    return {"value": text, "raw": raw, "status": "present"}


def clean_gpu_text(raw: Any) -> Dict[str, Any]:
    cleaned = _clean_text(raw)
    if not cleaned:
        return {"value": None, "raw": raw, "status": "missing"}
    if _EXCEL_ERROR_RE.match(cleaned):
        return {"value": None, "raw": raw, "status": "invalid"}
    if cleaned.lower() in _UNKNOWN_PLACEHOLDER_TOKENS:
        return {"value": None, "raw": raw, "status": "missing"}
    text = cleaned.replace("™", "").replace("®", "")
    text = re.sub(r"\s+", " ", text).strip()
    return {"value": text, "raw": raw, "status": "present"}


def parse_ram(raw: Any) -> Dict[str, Any]:
    cleaned = _clean_text(raw)
    if not cleaned:
        return {
            "capacity_gb": None,
            "memory_type": None,
            "expandable_max_gb": None,
            "raw": raw,
            "status": "missing",
            "issues": [],
        }

    issues: List[Dict[str, str]] = []
    # Split base configuration from expandable/upgradable clause so max RAM isn't confused with installed RAM
    parts = re.split(r"(?:,|;|\bexpandable\b|\bupgradable\b|\bupgradeable\b|\bup\s*to\b|\bupto\b)", cleaned, maxsplit=1, flags=re.IGNORECASE)
    base_part = parts[0]
    tail_part = cleaned[len(base_part):] if len(parts) > 1 else ""

    m_base = re.search(r"(\d+(?:\.\d+)?)\s*(GB|TB|MB)\b", base_part, flags=re.IGNORECASE)
    if not m_base:
        return {
            "capacity_gb": None,
            "memory_type": None,
            "expandable_max_gb": None,
            "raw": raw,
            "status": "invalid",
            "issues": [{"severity": "error", "code": "invalid_ram", "message": f"Unable to parse RAM capacity from {cleaned!r}"}],
        }

    num = float(m_base.group(1))
    unit = m_base.group(2).upper()
    if unit == "GB":
        cap_gb = int(round(num)) if num.is_integer() else None
    elif unit == "TB":
        cap_gb = int(round(num * DECIMAL_GB_PER_TB))
        issues.append({"severity": "info", "code": "ram_tb_decimal", "message": f"Converted {num:g} TB RAM using decimal 1 TB = {DECIMAL_GB_PER_TB} GB."})
    else:
        cap_gb = int(round(num / 1024))

    if cap_gb is None or cap_gb <= 0:
        return {
            "capacity_gb": None,
            "memory_type": None,
            "expandable_max_gb": None,
            "raw": raw,
            "status": "invalid",
            "issues": [{"severity": "error", "code": "invalid_ram_value", "message": f"Non-integer or non-positive RAM value in {cleaned!r}"}],
        }

    m_type = re.search(r"\b(LPDDR5X|LPDDR5|LPDDR4X|LPDDR4|DDR5|DDR4|DDR3|Unified)\b", base_part, flags=re.IGNORECASE)
    mem_type = m_type.group(1).upper() if m_type else None
    if mem_type == "UNIFIED":
        mem_type = "Unified"

    exp_gb: Optional[int] = None
    if tail_part:
        m_exp = re.search(r"(\d+(?:\.\d+)?)\s*(GB|TB)\b", tail_part, flags=re.IGNORECASE)
        if m_exp:
            ev = float(m_exp.group(1))
            exp_gb = int(round(ev * (DECIMAL_GB_PER_TB if m_exp.group(2).upper() == "TB" else 1)))
        issues.append({
            "severity": "info",
            "code": "ram_expandable_note",
            "message": f"Extracted installed RAM {cap_gb} GB (expandability note retained separately).",
        })

    return {
        "capacity_gb": cap_gb,
        "memory_type": mem_type,
        "expandable_max_gb": exp_gb,
        "raw": raw,
        "status": "present",
        "issues": issues,
    }


def parse_storage(raw: Any) -> Dict[str, Any]:
    cleaned = _clean_text(raw)
    if not cleaned:
        return {
            "capacity_gb": None,
            "advertised_tb": None,
            "storage_type": None,
            "expandable_max_gb": None,
            "raw": raw,
            "status": "missing",
            "issues": [],
        }

    issues: List[Dict[str, str]] = []
    parts = re.split(r"(?:,|;|\bexpandable\b|\bupgradable\b|\bupgradeable\b|\bup\s*to\b|\bupto\b)", cleaned, maxsplit=1, flags=re.IGNORECASE)
    base_part = parts[0]
    tail_part = cleaned[len(base_part):] if len(parts) > 1 else ""

    m_base = re.search(r"(\d+(?:\.\d+)?)\s*(TB|GB)\b", base_part, flags=re.IGNORECASE)
    if not m_base:
        return {
            "capacity_gb": None,
            "advertised_tb": None,
            "storage_type": None,
            "expandable_max_gb": None,
            "raw": raw,
            "status": "invalid",
            "issues": [{"severity": "error", "code": "invalid_storage", "message": f"Unable to parse storage capacity from {cleaned!r}"}],
        }

    num = float(m_base.group(1))
    unit = m_base.group(2).upper()
    adv_tb: Optional[float] = None
    if unit == "TB":
        adv_tb = num
        cap_gb = int(round(num * DECIMAL_GB_PER_TB))
        issues.append({
            "severity": "info",
            "code": "tb_decimal_conversion",
            "message": f"Converted advertised {num:g} TB to {cap_gb} GB (decimal 1 TB = {DECIMAL_GB_PER_TB} GB; not assumed 1024 GiB).",
        })
    else:
        cap_gb = int(round(num))

    if cap_gb <= 0:
        return {
            "capacity_gb": None,
            "advertised_tb": None,
            "storage_type": None,
            "expandable_max_gb": None,
            "raw": raw,
            "status": "invalid",
            "issues": [{"severity": "error", "code": "invalid_storage_value", "message": f"Non-positive storage value in {cleaned!r}"}],
        }

    m_type = re.search(
        r"\b(PCIe\s+NVMe\s+SSD|PCIe\s+SSD|NVMe\s+SSD|SSD|UFS\s*4\.0|UFS\s*3\.1|UFS|eMMC|HDD)\b",
        base_part,
        flags=re.IGNORECASE,
    )
    storage_type = re.sub(r"\s+", " ", m_type.group(1)).strip() if m_type else None
    if storage_type:
        # Canonicalize casing cleanly
        storage_type = (
            storage_type.replace("pcie", "PCIe")
            .replace("PCIE", "PCIe")
            .replace("nvme", "NVMe")
            .replace("ssd", "SSD")
            .replace("ufs", "UFS")
            .replace("hdd", "HDD")
        )

    exp_gb: Optional[int] = None
    if tail_part:
        m_exp = re.search(r"(\d+(?:\.\d+)?)\s*(TB|GB)\b", tail_part, flags=re.IGNORECASE)
        if m_exp:
            ev = float(m_exp.group(1))
            exp_gb = int(round(ev * (DECIMAL_GB_PER_TB if m_exp.group(2).upper() == "TB" else 1)))
        issues.append({
            "severity": "info",
            "code": "storage_expandable_note",
            "message": f"Extracted base storage {cap_gb} GB (expandability note retained separately).",
        })

    return {
        "capacity_gb": cap_gb,
        "advertised_tb": adv_tb,
        "storage_type": storage_type,
        "expandable_max_gb": exp_gb,
        "raw": raw,
        "status": "present",
        "issues": issues,
    }


def parse_display_size(raw: Any, header_hint_unit: Optional[str] = "in") -> Dict[str, Any]:
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return {
            "display_size_in": None,
            "display_size_cm": None,
            "source_unit": None,
            "conversion_applied": False,
            "raw": raw,
            "status": "missing",
            "issues": [],
        }

    issues: List[Dict[str, str]] = []
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        val = float(raw)
        if val <= 0:
            return {
                "display_size_in": None,
                "display_size_cm": None,
                "source_unit": None,
                "conversion_applied": False,
                "raw": raw,
                "status": "invalid",
                "issues": [{"severity": "error", "code": "invalid_display_size", "message": f"Non-positive display size {raw!r}"}],
            }
        if header_hint_unit == "cm":
            size_in = round(val / CM_PER_INCH, 2)
            issues.append({
                "severity": "info",
                "code": "display_cm_to_in",
                "message": f"Converted {val:g} cm to {size_in:.2f} in (1 in = {CM_PER_INCH} cm).",
            })
            return {
                "display_size_in": size_in,
                "display_size_cm": round(val, 2),
                "source_unit": "cm",
                "conversion_applied": True,
                "raw": raw,
                "status": "present",
                "issues": issues,
            }
        return {
            "display_size_in": round(val, 2),
            "display_size_cm": None,
            "source_unit": "in",
            "conversion_applied": False,
            "raw": raw,
            "status": "present",
            "issues": issues,
        }

    cleaned = _clean_text(raw)
    assert cleaned is not None

    # Strictly match clean number + optional valid unit; reject malformed strings like "16''1"
    m_cm = re.fullmatch(r"(\d+(?:\.\d+)?)\s*(?:cm|cms|centimeters?)", cleaned, flags=re.IGNORECASE)
    if m_cm:
        cm_val = float(m_cm.group(1))
        if cm_val <= 0:
            return {
                "display_size_in": None,
                "display_size_cm": None,
                "source_unit": "cm",
                "conversion_applied": False,
                "raw": raw,
                "status": "invalid",
                "issues": [{"severity": "error", "code": "invalid_display_size", "message": f"Non-positive cm display size {cleaned!r}"}],
            }
        in_val = round(cm_val / CM_PER_INCH, 2)
        issues.append({
            "severity": "info",
            "code": "display_cm_to_in",
            "message": f"Converted {cm_val:g} cm to {in_val:.2f} in (1 in = {CM_PER_INCH} cm).",
        })
        return {
            "display_size_in": in_val,
            "display_size_cm": round(cm_val, 2),
            "source_unit": "cm",
            "conversion_applied": True,
            "raw": raw,
            "status": "present",
            "issues": issues,
        }

    m_in = re.fullmatch(r"(\d+(?:\.\d+)?)\s*(?:\"|''|in|inch|inches)?", cleaned, flags=re.IGNORECASE)
    if m_in:
        in_val = float(m_in.group(1))
        if in_val <= 0:
            return {
                "display_size_in": None,
                "display_size_cm": None,
                "source_unit": "in",
                "conversion_applied": False,
                "raw": raw,
                "status": "invalid",
                "issues": [{"severity": "error", "code": "invalid_display_size", "message": f"Non-positive display size {cleaned!r}"}],
            }
        return {
            "display_size_in": round(in_val, 2),
            "display_size_cm": None,
            "source_unit": "in",
            "conversion_applied": False,
            "raw": raw,
            "status": "present",
            "issues": issues,
        }

    return {
        "display_size_in": None,
        "display_size_cm": None,
        "source_unit": None,
        "conversion_applied": False,
        "raw": raw,
        "status": "invalid",
        "issues": [{
            "severity": "error",
            "code": "malformed_display_size",
            "message": f"Malformed display size {cleaned!r}; retained as null rather than guessing.",
        }],
    }


def parse_display_resolution(raw: Any) -> Dict[str, Any]:
    cleaned = _clean_text(raw)
    if not cleaned:
        return {
            "width_px": None,
            "height_px": None,
            "resolution_label": None,
            "display_panel_or_finish": None,
            "marketing_tier": None,
            "raw": raw,
            "status": "missing",
            "issues": [],
        }

    m_dim = re.search(r"(\d{3,4})\s*[xX×*]\s*(\d{3,4})", cleaned)
    if not m_dim:
        return {
            "width_px": None,
            "height_px": None,
            "resolution_label": None,
            "display_panel_or_finish": cleaned,
            "marketing_tier": None,
            "raw": raw,
            "status": "invalid",
            "issues": [{"severity": "error", "code": "invalid_resolution", "message": f"Could not parse pixel resolution from {cleaned!r}"}],
        }

    w = int(m_dim.group(1))
    h = int(m_dim.group(2))
    res_label = f"{w}x{h}"

    # Extract marketing tier like FHD+, FHD, QHD+, UHD, 4K
    m_tier = re.search(r"\b(FHD\+|FHD|QHD\+|QHD|WUXGA|WQXGA|WQHD|UHD|4K|HD\+|HD)\b", cleaned, flags=re.IGNORECASE)
    tier = m_tier.group(1).upper() if m_tier else None

    # Extract panel/finish text after '/' or remainder after removing pixel dims & parens
    panel_finish: Optional[str] = None
    if "/" in cleaned:
        after_slash = _clean_text(cleaned.split("/", 1)[1])
        if after_slash:
            panel_finish = after_slash
    else:
        rem = cleaned[:m_dim.start()] + cleaned[m_dim.end():]
        rem = re.sub(r"\(\s*\)", "", rem)
        rem = re.sub(r"^[\s/,-]+|[\s/,-]+$", "", rem).strip()
        if rem and rem.strip("()") != (tier or ""):
            panel_finish = rem.strip("() ")

    return {
        "width_px": w,
        "height_px": h,
        "resolution_label": res_label,
        "display_panel_or_finish": panel_finish,
        "marketing_tier": tier,
        "raw": raw,
        "status": "present",
        "issues": [],
    }


def parse_refresh_rate(raw: Any) -> Dict[str, Any]:
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return {"refresh_hz": None, "raw": raw, "status": "missing", "issues": []}

    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        val = float(raw)
        if val.is_integer() and 24 <= int(val) <= 600:
            return {"refresh_hz": int(val), "raw": raw, "status": "present", "issues": []}
        return {
            "refresh_hz": None,
            "raw": raw,
            "status": "invalid",
            "issues": [{"severity": "error", "code": "invalid_refresh_rate", "message": f"Invalid refresh rate {raw!r}"}],
        }

    cleaned = _clean_text(raw)
    assert cleaned is not None
    m = re.fullmatch(r"(\d+)\s*(?:hz)?", cleaned, flags=re.IGNORECASE)
    if not m:
        return {
            "refresh_hz": None,
            "raw": raw,
            "status": "invalid",
            "issues": [{"severity": "error", "code": "invalid_refresh_rate", "message": f"Malformed refresh rate {cleaned!r}"}],
        }
    hz = int(m.group(1))
    if not (24 <= hz <= 600):
        return {
            "refresh_hz": None,
            "raw": raw,
            "status": "invalid",
            "issues": [{"severity": "error", "code": "out_of_range_refresh_rate", "message": f"Refresh rate {hz} Hz is outside plausible bounds (24-600 Hz)."}],
        }
    return {"refresh_hz": hz, "raw": raw, "status": "present", "issues": []}


def parse_megapixels(raw: Any) -> Dict[str, Any]:
    """Parse camera effective megapixels, preserving valid decimals and integer compatibility."""
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return {"megapixels": None, "raw": raw, "status": "missing", "issues": []}

    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        val = float(raw)
    elif isinstance(raw, str):
        cleaned = _clean_text(raw)
        assert cleaned is not None
        m = re.fullmatch(r"(\d+(?:\.\d+)?)\s*(?:mp|megapixels?)?", cleaned, flags=re.IGNORECASE)
        if not m:
            return {
                "megapixels": None,
                "raw": raw,
                "status": "invalid",
                "issues": [{"severity": "error", "code": "invalid_megapixels", "message": f"Malformed megapixels value {cleaned!r}"}],
            }
        val = float(m.group(1))
    else:
        return {
            "megapixels": None,
            "raw": raw,
            "status": "invalid",
            "issues": [{"severity": "error", "code": "invalid_megapixels", "message": f"Invalid megapixels value {raw!r}"}],
        }

    if val != val or val in (float("inf"), float("-inf")) or not (8.0 <= val <= 200.0):
        return {
            "megapixels": None,
            "raw": raw,
            "status": "invalid",
            "issues": [{"severity": "error", "code": "out_of_range_megapixels", "message": f"Megapixels {val!r} outside valid bounds (8-200 MP)."}],
        }

    normalized = int(val) if val.is_integer() else round(val, 2)
    return {"megapixels": normalized, "raw": raw, "status": "present", "issues": []}


def parse_watts_rms(raw: Any) -> Dict[str, Any]:
    """Parse speaker continuous RMS output wattage, preserving valid decimals and integer compatibility."""
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return {"watts_rms": None, "raw": raw, "status": "missing", "issues": []}

    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        val = float(raw)
    elif isinstance(raw, str):
        cleaned = _clean_text(raw)
        assert cleaned is not None
        m = re.fullmatch(r"(\d+(?:\.\d+)?)\s*(?:w(?:\s*rms)?|watts?(?:\s*rms)?)?", cleaned, flags=re.IGNORECASE)
        if not m:
            return {
                "watts_rms": None,
                "raw": raw,
                "status": "invalid",
                "issues": [{"severity": "error", "code": "invalid_watts_rms", "message": f"Malformed RMS wattage value {cleaned!r}"}],
            }
        val = float(m.group(1))
    else:
        return {
            "watts_rms": None,
            "raw": raw,
            "status": "invalid",
            "issues": [{"severity": "error", "code": "invalid_watts_rms", "message": f"Invalid RMS wattage value {raw!r}"}],
        }

    if not (2.0 <= val <= 2000.0):
        return {
            "watts_rms": None,
            "raw": raw,
            "status": "invalid",
            "issues": [{"severity": "error", "code": "out_of_range_watts_rms", "message": f"RMS wattage {val!r} outside valid bounds (2-2000 W RMS)."}],
        }

    normalized = int(val) if val.is_integer() else round(val, 2)
    return {"watts_rms": normalized, "raw": raw, "status": "present", "issues": []}


def parse_battery(raw: Any) -> Dict[str, Any]:
    cleaned = _clean_text(raw)
    if not cleaned:
        return {
            "battery_wh": None,
            "battery_mah": None,
            "source_unit": None,
            "raw": raw,
            "status": "missing",
            "issues": [],
        }

    compact_num = cleaned.replace(",", "")
    m_wh = re.fullmatch(r"(\d+(?:\.\d+)?)\s*(?:whr|wh)", compact_num, flags=re.IGNORECASE)
    if m_wh:
        wh = float(m_wh.group(1))
        if wh <= 0:
            return {
                "battery_wh": None,
                "battery_mah": None,
                "source_unit": "Wh",
                "raw": raw,
                "status": "invalid",
                "issues": [{"severity": "error", "code": "invalid_battery_wh", "message": f"Non-positive battery Wh {cleaned!r}"}],
            }
        return {
            "battery_wh": round(wh, 2),
            "battery_mah": None,
            "source_unit": "Wh",
            "raw": raw,
            "status": "present",
            "issues": [],
        }

    m_mah = re.fullmatch(r"(\d+(?:\.\d+)?)\s*mah", compact_num, flags=re.IGNORECASE)
    if m_mah:
        mah_f = float(m_mah.group(1))
        if mah_f <= 0 or not mah_f.is_integer():
            return {
                "battery_wh": None,
                "battery_mah": None,
                "source_unit": "mAh",
                "raw": raw,
                "status": "invalid",
                "issues": [{"severity": "error", "code": "invalid_battery_mah", "message": f"Invalid battery mAh {cleaned!r}"}],
            }
        return {
            "battery_wh": None,
            "battery_mah": int(mah_f),
            "source_unit": "mAh",
            "raw": raw,
            "status": "present",
            "issues": [],
        }

    return {
        "battery_wh": None,
        "battery_mah": None,
        "source_unit": None,
        "raw": raw,
        "status": "invalid",
        "issues": [{"severity": "error", "code": "ambiguous_battery_unit", "message": f"Battery value {cleaned!r} must include Wh/Whr or mAh (never guessed or cross-converted)."}],
    }


def parse_inr_price(raw: Any) -> Dict[str, Any]:
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return {"amount_inr": None, "currency": CURRENCY_DEFAULT, "raw": raw, "status": "missing", "issues": []}

    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        val = float(raw)
        if val <= 0 or not val.is_integer():
            return {
                "amount_inr": None,
                "currency": CURRENCY_DEFAULT,
                "raw": raw,
                "status": "invalid",
                "issues": [{"severity": "error", "code": "invalid_price", "message": f"Invalid numeric INR price {raw!r}"}],
            }
        return {"amount_inr": int(val), "currency": CURRENCY_DEFAULT, "raw": raw, "status": "present", "issues": []}

    cleaned = _clean_text(raw)
    assert cleaned is not None
    if any(sym in cleaned for sym in ("$", "€", "£", "USD", "EUR", "GBP")):
        return {
            "amount_inr": None,
            "currency": None,
            "raw": raw,
            "status": "invalid",
            "issues": [{"severity": "error", "code": "non_inr_currency", "message": f"Expected INR price, found non-INR symbol in {cleaned!r}"}],
        }

    stripped = re.sub(r"^(?:₹|INR|Rs\.?)\s*", "", cleaned, flags=re.IGNORECASE).strip()
    if not re.fullmatch(r"\d[\d,]*", stripped):
        return {
            "amount_inr": None,
            "currency": CURRENCY_DEFAULT,
            "raw": raw,
            "status": "invalid",
            "issues": [{"severity": "error", "code": "malformed_price", "message": f"Unable to parse INR integer price from {cleaned!r}"}],
        }

    amount = int(stripped.replace(",", ""))
    if amount <= 0:
        return {
            "amount_inr": None,
            "currency": CURRENCY_DEFAULT,
            "raw": raw,
            "status": "invalid",
            "issues": [{"severity": "error", "code": "non_positive_price", "message": f"Non-positive INR price {amount}"}],
        }
    return {"amount_inr": amount, "currency": CURRENCY_DEFAULT, "raw": raw, "status": "present", "issues": []}


def _root_domain(host: str) -> str:
    host = host.lower().split(":")[0]
    parts = host.split(".")
    if len(parts) >= 3 and parts[-2] in ("co", "com", "org", "in") and len(parts[-1]) == 2:
        return ".".join(parts[-3:])
    if len(parts) >= 2:
        return ".".join(parts[-2:])
    return host


def classify_and_validate_url(raw: Any, declared_column_role: Optional[str] = None) -> Dict[str, Any]:
    cleaned = _clean_text(raw)
    if not cleaned:
        return {
            "url": None,
            "valid": False,
            "domain": None,
            "root_domain": None,
            "source_classification": None,
            "declared_column_role": declared_column_role,
            "role_mismatch": False,
            "is_exact_variant_url": False,
            "is_product_family_url": False,
            "url_slug_hints": {},
            "raw": raw,
            "status": "missing",
            "issues": [],
        }

    parsed = urlparse(cleaned)
    if parsed.scheme not in ("http", "https") or not parsed.netloc or "." not in parsed.netloc:
        return {
            "url": None,
            "valid": False,
            "domain": None,
            "root_domain": None,
            "source_classification": "invalid",
            "declared_column_role": declared_column_role,
            "role_mismatch": False,
            "is_exact_variant_url": False,
            "is_product_family_url": False,
            "url_slug_hints": {},
            "raw": raw,
            "status": "invalid",
            "issues": [{"severity": "error", "code": "invalid_url", "message": f"Invalid HTTP(S) URL: {cleaned!r}"}],
        }

    domain = parsed.netloc.lower()
    root = _root_domain(domain)
    path_low = (parsed.path or "").lower()
    frag_low = (parsed.fragment or "").lower()
    query_low = (parsed.query or "").lower()
    full_low = cleaned.lower()

    issues: List[Dict[str, str]] = []
    is_oem = root in MANUFACTURER_DOMAINS
    is_retailer = root in RETAILER_DOMAINS

    # Detect family/configurator/where-to-buy pages vs exact variant/SKU pages
    is_family = False
    is_exact = False

    if is_oem:
        has_sku_query = any(k in query_low for k in ("sku=", "selections=", "capacity=", "colour=", "color=", "pid="))
        has_config_slug = bool(
            re.search(r"(an\d{3}-\w+|15-[a-z0-9]+|\d+gb-(?:memory|ram)|1tb-storage|2tb-storage)", path_low)
        )
        has_locator_or_family = (
            frag_low == "models"
            or "/where-to-buy" in path_low
            or path_low.rstrip("/").endswith("/buy")
            or bool(re.fullmatch(r"/in/iphone-\d+(?:-pro)?/?", path_low))
        )
        if has_locator_or_family and not (has_sku_query or has_config_slug):
            is_family = True
            source_class = "manufacturer_product_family"
        else:
            is_exact = has_sku_query or has_config_slug
            source_class = "manufacturer_direct_store" if (is_exact or "store." in domain or "/shop/" in path_low) else "manufacturer_product_page"
            if not is_exact:
                is_family = True
    elif is_retailer:
        source_class = "retailer_offer"
        is_exact = bool(re.search(r"(/dp/[a-z0-9]+|/p/itm|\bpid=|\bfsn=)", full_low))
        is_family = not is_exact
    else:
        source_class = "unknown_external"

    role_mismatch = declared_column_role == "retailer_listing_url" and is_oem
    if role_mismatch:
        issues.append({
            "severity": "warning",
            "code": "manufacturer_url_in_retailer_column",
            "message": f"URL domain {domain!r} belongs to manufacturer {MANUFACTURER_DOMAINS[root]}, not a third-party retailer listing.",
        })

    if is_family:
        issues.append({
            "severity": "warning",
            "code": "general_product_family_url",
            "message": "URL points to a general product-family/locator page rather than an exact single-variant SKU offer.",
        })

    # Extract descriptive slug tokens to cross-check against row specs
    hints: Dict[str, Any] = {}
    m_size = re.search(r"(\d{2})-inch", path_low)
    if m_size:
        hints["screen_in_slug"] = int(m_size.group(1))
    m_year = re.search(r"/(20\d{2})-", path_low)
    if m_year:
        hints["year_slug"] = int(m_year.group(1))
    if "acer-nitro-5" in path_low:
        hints["model_slug_hint"] = "Nitro 5"
    if "/iphone-18-pro/" in path_low:
        hints["model_slug_hint"] = "iPhone 18 Pro"
    m_sku = re.search(r"(an\d{3}-[a-z0-9]+|15-[a-z0-9]+|len\d+[a-z0-9]+)", path_low)
    if m_sku:
        hints["sku_hint"] = m_sku.group(1).upper()

    return {
        "url": cleaned,
        "valid": True,
        "domain": domain,
        "root_domain": root,
        "source_classification": source_class,
        "declared_column_role": declared_column_role,
        "role_mismatch": role_mismatch,
        "is_exact_variant_url": is_exact,
        "is_product_family_url": is_family,
        "url_slug_hints": hints,
        "raw": raw,
        "status": "present",
        "issues": issues,
    }


def parse_verification_date(raw: Any) -> Dict[str, Any]:
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return {"iso_date": None, "raw": raw, "status": "missing", "issues": []}

    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        # Excel serial number (reasonable range 1990-2100 -> ~32874..73050)
        if 32874 <= raw <= 73050:
            dt = _EXCEL_EPOCH + timedelta(days=int(raw))
            return {"iso_date": dt.isoformat(), "raw": raw, "status": "present", "issues": []}
        return {
            "iso_date": None,
            "raw": raw,
            "status": "invalid",
            "issues": [{"severity": "error", "code": "invalid_date_serial", "message": f"Out-of-range Excel date serial {raw!r}"}],
        }

    cleaned = _clean_text(raw)
    assert cleaned is not None
    # Try ISO date / datetime first
    for candidate in (cleaned, cleaned.split("T")[0], cleaned.split(" ")[0]):
        try:
            dt = date.fromisoformat(candidate)
            return {"iso_date": dt.isoformat(), "raw": raw, "status": "present", "issues": []}
        except ValueError:
            pass

    for fmt in ("%d-%m-%Y", "%d/%m/%Y", "%Y/%m/%d", "%d %b %Y", "%d %B %Y"):
        try:
            dt = datetime.strptime(cleaned, fmt).date()
            return {"iso_date": dt.isoformat(), "raw": raw, "status": "present", "issues": []}
        except ValueError:
            continue

    return {
        "iso_date": None,
        "raw": raw,
        "status": "invalid",
        "issues": [{"severity": "error", "code": "invalid_date", "message": f"Unable to parse verification date {cleaned!r}"}],
    }
