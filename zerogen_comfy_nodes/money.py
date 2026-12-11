"""Amounts of money as the pack shows them. The API counts in micro-USD (millionths of a dollar)."""

from __future__ import annotations

MICRO = 1_000_000


def micro(dollars: float) -> int:
    return round(dollars * MICRO)


def usd(micro_usd: int | None) -> str:
    """$0.04, $1.25, $0.0035: cents when they're exact, up to four decimals when not."""
    if micro_usd is None:
        return "an unknown amount"
    dollars = micro_usd / MICRO
    text = f"{dollars:,.2f}"
    if round(dollars, 2) != round(dollars, 6):
        text = f"{dollars:,.4f}".rstrip("0")
    return f"${text}"
