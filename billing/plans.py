"""Word packs offered for sale.

Prices live in Stripe. A plan here names the Stripe Price to charge and the
number of words the purchase adds, so the two cannot drift apart silently:
the price shown to the customer is read from Stripe at run time.

``assets/billing_plans.json`` holds the packs and placeholder Price IDs. Each deployment
sets its real Price IDs in environment variables named ``STRIPE_PRICE_<PLAN ID>``, for
example ``STRIPE_PRICE_PACK_SMALL``, so test-mode and live-mode prices are kept in each
deployment's secrets and never in the repository.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass, replace
from pathlib import Path

PLACEHOLDER_PREFIX = "price_REPLACE"
PRICE_ENV_PREFIX = "STRIPE_PRICE_"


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


def price_env_name(plan_id: str) -> str:
    """The environment variable that overrides a plan's Price ID."""
    return PRICE_ENV_PREFIX + plan_id.upper().replace("-", "_")


def price_overrides(environ: Mapping[str, str], plan_ids) -> dict[str, str]:
    """Price IDs set in the environment for the given plans; blank values are ignored."""
    overrides = {}
    for plan_id in plan_ids:
        value = (environ.get(price_env_name(plan_id)) or "").strip()
        if value:
            overrides[plan_id] = value
    return overrides


def load_plans(path: Path, price_ids: Mapping[str, str] | None = None) -> dict[str, Plan]:
    """Load plans from a JSON list; an unreadable file or bad entry gives no plan.

    ``price_ids`` maps a plan id to the Price ID that replaces the one in the file.
    """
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
        if price_ids and price_ids.get(plan.id):
            plan = replace(plan, stripe_price_id=price_ids[plan.id])
        if plan.words > 0:
            plans[plan.id] = plan
    return plans


def plan_ids_in(path: Path) -> list[str]:
    """The plan ids listed in the file, for building overrides."""
    return list(load_plans(path))
