"""Word packs offered for sale.

Prices live in Stripe. A plan here names the Stripe Price to charge and the
number of words the purchase adds, so the two cannot drift apart silently:
the price shown to the customer is read from Stripe at run time.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

PLACEHOLDER_PREFIX = "price_REPLACE"


@dataclass(frozen=True)
class Plan:
    """A one-off purchase of words."""

    id: str
    label: str
    words: int
    stripe_price_id: str

    @property
    def configured(self) -> bool:
        """Whether a real Stripe Price has been entered."""
        return self.stripe_price_id.startswith("price_") and not self.stripe_price_id.startswith(
            PLACEHOLDER_PREFIX
        )


def load_plans(path: Path) -> dict[str, Plan]:
    """Load plans from a JSON list; an unreadable file or bad entry gives no plan."""
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    plans = {}
    for item in raw if isinstance(raw, list) else []:
        try:
            plan = Plan(
                id=str(item["id"]),
                label=str(item["label"]),
                words=int(item["words"]),
                stripe_price_id=str(item["stripe_price_id"]),
            )
        except (KeyError, TypeError, ValueError):
            continue
        if plan.words > 0:
            plans[plan.id] = plan
    return plans
