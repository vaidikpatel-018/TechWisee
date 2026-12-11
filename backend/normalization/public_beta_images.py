"""Select reviewed, attributed local photos for private catalogue display."""

import hashlib
import json
from pathlib import Path


PREVIEW_IMAGE_DIR = Path(__file__).resolve().parents[1] / "data" / "preview_images"
_LICENSES = {
    "CC BY 4.0": "https://creativecommons.org/licenses/by/4.0/",
    "CC BY-SA 4.0": "https://creativecommons.org/licenses/by-sa/4.0/",
    "CC BY-SA 2.0": "https://creativecommons.org/licenses/by-sa/2.0/",
}


def load_preview_images(data_dir, products, image_dir=PREVIEW_IMAGE_DIR):
    """Require both research permissions and explicit review of the local file and variant."""
    try:
        permissions = json.loads((data_dir / "image_permissions.json").read_text(encoding="utf-8"))["records"]
        manifest = json.loads((image_dir / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, ValueError, KeyError, TypeError):
        return {}
    if not isinstance(permissions, list) or not isinstance(manifest, dict):
        return {}

    by_id = {}
    for item in permissions:
        if isinstance(item, dict) and isinstance(item.get("product_id"), str):
            by_id.setdefault(item["product_id"], []).append(item)

    images = {}
    credit_fields = ("title", "author", "source_url", "license", "license_url", "caption", "changes")
    for product in products:
        pid = product["id"]
        review = manifest.get(pid)
        candidates = by_id.get(pid, [])
        if (
            not isinstance(review, dict)
            or not all(isinstance(review.get(key), str) and review[key] for key in credit_fields)
            or len(candidates) != 1
            or not pid.isascii()
            or not pid.replace("-", "").isalnum()
        ):
            continue
        permission = candidates[0]
        if (
            review.get("model_number") != product.get("model_number")
            or review.get("configuration") != product.get("configuration")
            or permission.get("name") != product.get("name")
            or permission.get("category") != product.get("category")
            or permission.get("exact_identity") != review.get("exact_identity")
            or permission.get("permission_status") != "cleared_open_license_with_attribution"
            or permission.get("website_display_permitted") is not True
            or permission.get("redistribution_permitted") is not True
            or permission.get("image_source_url") != review.get("source_url")
            or not str(review.get("source_url") or "").startswith("https://commons.wikimedia.org/wiki/File:")
            or not str(review.get("original_url") or "").startswith("https://upload.wikimedia.org/wikipedia/commons/")
            or permission.get("copyright_holder") != review.get("author")
            or permission.get("license") != review.get("license")
            or _LICENSES.get(review["license"]) != review["license_url"]
            or permission.get("license_url") != review["license_url"]
            or not permission.get("attribution_requirement")
            or not review.get("identity_evidence")
        ):
            continue
        path = image_dir / f"{pid}.jpg"
        try:
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
        except OSError:
            continue
        if digest != review.get("sha256"):
            continue
        images[pid] = {key: review[key] for key in credit_fields}
    return images
