"""
Shared formatting utilities for TechWisee.
"""


def format_inr(amount: float | int) -> str:
    """Format an integer/float amount in Indian Rupee grouping (e.g. 1,34,900)."""
    val = int(round(amount))
    sign = "-" if val < 0 else ""
    s = str(abs(val))
    if len(s) <= 3:
        return f"{sign}₹{s}"
    last3 = s[-3:]
    rest = s[:-3]
    groups = []
    while len(rest) > 2:
        groups.append(rest[-2:])
        rest = rest[:-2]
    if rest:
        groups.append(rest)
    return f"{sign}₹{','.join(reversed(groups))},{last3}"
