"""
TechWisee Side-by-Side Comparison Engine.
Compares two products in the same category across category-specific dimensions,
highlights meaningful differences without blindly declaring one universally better,
and generates a personalized verdict based on the user's preferences.
"""

from typing import Any, Dict, List
from backend.categories.registry import CATEGORIES
from backend.data.catalog import get_product_by_id
from backend.utils import format_inr


def _format_value(val: Any, field: Dict[str, Any]) -> str:
    if val is None:
        return "—"
    if field.get("format") == "currency":
        return format_inr(val)
    unit = field.get("unit", "")
    if isinstance(val, float):
        txt = f"{val:.1f}" if val % 1 else f"{int(val)}"
    else:
        txt = str(val)
    return f"{txt}{' ' + unit if unit and unit != '\"' and unit != '/10' else unit}"


def _resolve_numeric(product: Dict[str, Any], field: Dict[str, Any]) -> float | None:
    key = field.get("score_key") or field["key"]
    if key == "price":
        return float(product["price"])
    val = product["specs"].get(key)
    if isinstance(val, (int, float)):
        return float(val)
    return None


def compare_products(
    product_a_id: str,
    product_b_id: str,
    user_answers: Dict[str, Any] | None = None,
) -> Dict[str, Any]:
    prod_a = get_product_by_id(product_a_id)
    prod_b = get_product_by_id(product_b_id)
    if not prod_a or not prod_b:
        raise ValueError("One or both product IDs were not found.")
    if prod_a["category"] != prod_b["category"]:
        raise ValueError("Side-by-side comparison requires two products from the same category.")

    category_id = prod_a["category"]
    cat = CATEGORIES[category_id]
    answers = user_answers or {}

    rows: List[Dict[str, Any]] = []
    a_wins: List[str] = []
    b_wins: List[str] = []
    key_differences: List[str] = []

    for field in cat["comparison_fields"]:
        key = field["key"]
        raw_a = prod_a["price"] if key == "price" else prod_a["specs"].get(key)
        raw_b = prod_b["price"] if key == "price" else prod_b["specs"].get(key)
        disp_a = _format_value(raw_a, field)
        disp_b = _format_value(raw_b, field)

        num_a = _resolve_numeric(prod_a, field)
        num_b = _resolve_numeric(prod_b, field)
        better_rule = field.get("better", "context")

        # Contextual overrides based on user intent (never assume bigger/heavier is always better)
        if better_rule == "context_lower":
            # Weight: lighter is objectively nicer for portability unless desktop-bound
            effective_rule = "lower" if answers.get("priority") != "performance" else "context"
        elif better_rule == "context_higher":
            effective_rule = "context"
        else:
            effective_rule = better_rule

        winner = "tie"
        meaningful_diff = False

        if num_a is not None and num_b is not None and effective_rule in ("higher", "lower"):
            spread = abs(num_a - num_b)
            scale = max(abs(num_a), abs(num_b), 1.0)
            if spread / scale >= 0.04:
                meaningful_diff = True
                if effective_rule == "higher":
                    winner = "a" if num_a > num_b else "b"
                else:
                    winner = "a" if num_a < num_b else "b"
        elif disp_a != disp_b:
            meaningful_diff = True

        if winner == "a":
            a_wins.append(field["label"])
            key_differences.append(f"{prod_a['model']} leads in {field['label']} ({disp_a} vs {disp_b})")
        elif winner == "b":
            b_wins.append(field["label"])
            key_differences.append(f"{prod_b['model']} leads in {field['label']} ({disp_b} vs {disp_a})")

        rows.append({
            "key": key,
            "label": field["label"],
            "value_a": disp_a,
            "value_b": disp_b,
            "winner": winner,
            "meaningful_diff": meaningful_diff,
        })

    # Personalized Final Verdict
    usage = answers.get("usage", "")
    priority = answers.get("priority", "")
    price_diff = abs(prod_a["price"] - prod_b["price"])
    cheaper = prod_a if prod_a["price"] < prod_b["price"] else prod_b

    a_score = len(a_wins)
    b_score = len(b_wins)

    # Weight verdict toward user's stated priorities
    if priority == "value" and price_diff >= 2500:
        verdict_headline = f"Best for your value priority: {cheaper['full_name']}"
        verdict_body = (
            f"Since you prioritized value for money, {cheaper['full_name']} saves {format_inr(price_diff)} "
            f"while staying competitive across core specs. Choose the alternative only if you specifically need "
            f"its advantages in {', '.join((b_wins if cheaper['id'] == prod_a['id'] else a_wins)[:2]) or 'specialty hardware'}."
        )
    elif usage == "gaming" or priority == "performance":
        perf_pick = prod_a if a_score >= b_score else prod_b
        other = prod_b if perf_pick["id"] == prod_a["id"] else prod_a
        verdict_headline = f"Stronger fit for your performance focus: {perf_pick['full_name']}"
        verdict_body = (
            f"For your {usage or 'performance'} workflow, {perf_pick['full_name']} pulls ahead on key spec benchmarks "
            f"({', '.join((a_wins if perf_pick['id'] == prod_a['id'] else b_wins)[:3]) or 'overall capability'}). "
            f"Meanwhile, {other['full_name']} remains compelling if {', '.join((b_wins if perf_pick['id'] == prod_a['id'] else a_wins)[:2]) or 'its ergonomics and price'} matter more."
        )
    elif a_score == b_score:
        verdict_headline = "Too close to declare a single universal winner — choose by trade-off"
        verdict_body = (
            f"Both models trade blows cleanly: {prod_a['model']} wins on {', '.join(a_wins[:2]) or 'its balance'}, "
            f"while {prod_b['model']} counters with {', '.join(b_wins[:2]) or 'its own strengths'}. "
            f"Pick based on which everyday trade-off matters most to you."
        )
    else:
        edge = prod_a if a_score > b_score else prod_b
        runner = prod_b if edge["id"] == prod_a["id"] else prod_a
        edge_wins = a_wins if edge["id"] == prod_a["id"] else b_wins
        runner_wins = b_wins if edge["id"] == prod_a["id"] else a_wins
        verdict_headline = f"Slight overall edge for your profile: {edge['full_name']}"
        verdict_body = (
            f"{edge['full_name']} holds measurable advantages in {', '.join(edge_wins[:3])}. "
            f"However, {runner['full_name']} is still the smarter pick if you value "
            f"{', '.join(runner_wins[:2]) or 'a lower price or distinct form factor'}."
        )

    return {
        "category_id": category_id,
        "category_name": cat["name"],
        "product_a": prod_a,
        "product_b": prod_b,
        "rows": rows,
        "key_differences": key_differences[:5],
        "advantages": {
            "a": {"pros": prod_a["highlights"], "cons": prod_a["caveats"], "spec_leads": a_wins},
            "b": {"pros": prod_b["highlights"], "cons": prod_b["caveats"], "spec_leads": b_wins},
        },
        "verdict": {
            "headline": verdict_headline,
            "summary": verdict_body,
            "tailored_to_user": bool(answers),
        },
    }
