"""Local spending protection: dated prices, per-operation limits and a cumulative ledger.

The guard covers requests this application sends. It cannot see or limit what other programs
spend with the same provider account, and its costs are estimates from the configured prices.
"""

import json
from datetime import UTC, datetime
from functools import cache
from pathlib import Path
from urllib.parse import urlparse

from pymongo import ReturnDocument

from .models import Problem

EXHAUSTED = "budget_exhausted"
LEDGER = "application"
DEFAULT_PRICES = Path(__file__).with_name("pricing.json")
FREE = {"input_cache_hit": 0.0, "input_cache_miss": 0.0, "output": 0.0, "as_of": None}


def exhausted(message):
    return Problem(message, 402, EXHAUSTED)


@cache
def price_table(path):
    return json.loads(Path(path).read_text(encoding="utf8"))


def rates(cfg, target, at=None):
    """Per-million-token prices for this model now, or None when no price is configured."""
    if getattr(target, "local", False):
        return FREE
    table = price_table(getattr(cfg, "llm_pricing_file", "") or str(DEFAULT_PRICES))
    host = urlparse(getattr(target, "base_url", "")).hostname
    at = at or datetime.now(UTC)
    for row in table["prices"]:
        if row["host"] == host and target.model in row["models"]:
            peak = at.weekday() < 5 and any(a <= at.hour < b for a, b in row.get("peak_utc_hours", []))
            factor = 1.0 if peak or "off_peak_multiplier" not in row else row["off_peak_multiplier"]
            return dict(
                {key: row[key] * factor for key in ("input_cache_hit", "input_cache_miss", "output")},
                as_of=table["as_of"],
            )
    return None


def cost(rate, cache_hit, cache_miss, output):
    return (
        cache_hit * rate["input_cache_hit"]
        + cache_miss * rate["input_cache_miss"]
        + output * rate["output"]
    ) / 1_000_000


class Budget:
    """Limits for one analysis, rewrite or reevaluation. Every HTTP attempt is counted."""

    def __init__(self, max_requests=0, max_tokens=0, max_cost=0.0):
        self.max_requests, self.max_tokens, self.max_cost = max_requests, max_tokens, max_cost
        self.requests, self.tokens, self.cost = 0, 0, 0.0
        self.exhausted = None

    @classmethod
    def configured(cls, cfg):
        return cls(cfg.analysis_max_requests, cfg.analysis_max_tokens, cfg.analysis_max_cost_usd)

    def reserve(self, tokens, estimate):
        """Refuse an attempt whose worst case does not fit in what is left."""
        reason = None
        if self.max_requests and self.requests >= self.max_requests:
            reason = f"the limit of {self.max_requests} model requests was reached"
        elif self.max_tokens and self.tokens + tokens > self.max_tokens:
            reason = f"the next request could exceed the limit of {self.max_tokens} tokens"
        elif self.max_cost and estimate is not None and self.cost + estimate > self.max_cost:
            reason = f"the next request could exceed the cost limit of ${self.max_cost:.2f}"
        if reason:
            self.exhausted = "Processing budget reached: " + reason + "."
            raise exhausted(self.exhausted)
        self.requests += 1
        self.tokens += tokens
        self.cost += estimate or 0.0
        return tokens, estimate or 0.0

    def settle(self, held, tokens, actual):
        """Replace a reservation with what the attempt really used, when that is known."""
        if tokens is not None:
            self.tokens += tokens - held[0]
        if actual is not None:
            self.cost += actual - held[1]


class Ledger:
    """Cumulative spend against one allowance, stored in MongoDB and updated atomically.

    The application-wide ledger is the default. A feature that needs its own tighter cumulative
    limit keeps a second ledger under another name; its requests are held against both.
    """

    def __init__(self, db, allowance=None, name=LEDGER, setting="LLM_SPEND_ALLOWANCE_USD"):
        self.db = db
        self.allowance = allowance
        self.name, self.setting = name, setting

    async def open(self):
        """Create the ledger. A newly configured allowance starts a new count.

        Reservations left by an interrupted process count as spent: the provider may have billed.
        """
        await self.db.spend_ledger.update_one(
            {"_id": self.name},
            {"$setOnInsert": {"allowance_usd": self.allowance, "spent_usd": 0.0, "reserved_usd": 0.0,
                              "lifetime_usd": 0.0}},
            upsert=True,
        )
        row = await self.db.spend_ledger.find_one({"_id": self.name})
        stale = row.get("reserved_usd", 0.0)
        renewed = self.allowance != row.get("allowance_usd")
        await self.db.spend_ledger.update_one(
            {"_id": self.name},
            {
                "$set": {
                    "allowance_usd": self.allowance,
                    "reserved_usd": 0.0,
                    "spent_usd": 0.0 if renewed else row.get("spent_usd", 0.0) + stale,
                    "updated_at": datetime.now(UTC),
                },
                "$inc": {"lifetime_usd": stale},
            },
        )

    async def reserve(self, estimate):
        if self.allowance is None:
            return 0.0
        if estimate is None:
            raise exhausted(
                "No price is configured for this model, so the spending allowance cannot be enforced. "
                f"Add the model to LLM_PRICING_FILE or remove {self.setting}."
            )
        held = await self.db.spend_ledger.find_one_and_update(
            {
                "_id": self.name,
                "$expr": {"$lte": [{"$add": ["$spent_usd", "$reserved_usd", estimate]}, self.allowance]},
            },
            {"$inc": {"reserved_usd": estimate}},
            return_document=ReturnDocument.AFTER,
        )
        if held is None:
            raise exhausted(
                "The configured spending allowance does not cover the next request. "
                f"Raise {self.setting} after checking your provider balance."
            )
        return estimate

    async def settle(self, held, actual):
        spent = held if actual is None else actual
        await self.db.spend_ledger.update_one(
            {"_id": self.name},
            {"$inc": {"reserved_usd": -held, "spent_usd": spent, "lifetime_usd": spent}},
        )
