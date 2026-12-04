"""
Canonical GS1 Barcode (GTIN-8 / UPC-12 / EAN-13 / GTIN-14) Normalization & Check-Digit Validation.

All valid GS1 identifiers normalize cleanly to zero-padded 14-digit `gtin_14` strings
with verified Mod-10 check digits. Having a valid GS1 checksum confirms only structural
barcode validity—never factual OEM variant ownership without verified provenance.
"""

import re
from typing import Dict

_GTIN_FORMAT_BY_LEN: Dict[int, str] = {
    8: "GTIN-8",
    12: "UPC-12",
    13: "EAN-13",
    14: "GTIN-14",
}


def compute_gs1_check_digit(first_13_digits: str) -> str:
    """Compute GS1 Mod-10 check digit over a 13-digit prefix (0-padded GTIN-14 body)."""
    if len(first_13_digits) != 13 or not first_13_digits.isdigit():
        raise ValueError(f"Expected 13 numeric digits before check digit, got {first_13_digits!r}.")
    total = 0
    for idx, ch in enumerate(first_13_digits):
        weight = 3 if idx % 2 == 0 else 1
        total += int(ch) * weight
    return str((10 - (total % 10)) % 10)


def is_valid_gs1_gtin14(gtin_14: str) -> bool:
    """Return True strictly for valid 14-digit canonical GS1 GTIN strings with valid Mod-10 checksum."""
    if not isinstance(gtin_14, str) or len(gtin_14) != 14 or not gtin_14.isdigit():
        return False
    return compute_gs1_check_digit(gtin_14[:13]) == gtin_14[13]


def normalize_gtin(raw: str) -> Dict[str, str]:
    """
    Validate and zero-pad a GTIN-8, UPC-12, EAN-13, or GTIN-14 string to canonical 14 digits.
    """
    if not isinstance(raw, str) or not raw.strip():
        raise ValueError("GTIN value must be a non-empty string.")
    digits = re.sub(r"[\s-]+", "", raw.strip())
    if not digits.isdigit():
        raise ValueError(f"GTIN contains non-numeric characters: {raw!r}.")
    gtin_format = _GTIN_FORMAT_BY_LEN.get(len(digits))
    if gtin_format is None:
        raise ValueError(
            f"Unsupported GTIN digit length ({len(digits)}): expected 8, 12, 13, or 14 digits."
        )
    canonical_14 = digits.zfill(14)
    if not is_valid_gs1_gtin14(canonical_14):
        raise ValueError(f"Invalid GS1 check digit for {gtin_format} {digits!r}.")
    return {
        "gtin_14": canonical_14,
        "gtin_format": gtin_format,
        "gtin_raw": digits,
    }
