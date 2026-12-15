"""Reserve whole calls before planning using a frozen, conservative reference estimate."""

from decimal import ROUND_CEILING, Decimal

from ..analytics_pricing import RATES, price_id
from .policy import GateError

# Budget for instructions, schema and message framing in addition to the serialized context.
OVERHEAD = 32768


def reservation(profile, config):
    cents = profile.get("run_budget_cents")
    if cents is None:
        return None
    inputs = config["max_context_bytes"] + OVERHEAD
    outputs = config["max_output_tokens"]
    costs = []
    for choice in config["roles"].values():
        rates = RATES.get(choice["provider"], {}).get(price_id(choice["provider"], choice["model"]))
        if not rates:
            raise GateError("Run budget requires a priced model for every agent. No inference started.")
        base, output, _ = (Decimal(str(value)) for value in rates)
        # Reserve the higher reference tier for long contexts. No cache discounts.
        if inputs > 200000:
            base *= 2
            output *= Decimal("1.5")
        costs.append(
            int(((inputs * base + outputs * output) / 10000).to_integral_value(rounding=ROUND_CEILING))
        )
    # Five mandatory roles, then each discretionary call at the highest role price.
    required = sum(costs)
    if required > cents:
        raise GateError(f"Run budget too low. Reserve at least ${required / 100:.2f} for the five roles.")
    extra = (cents - required) // max(costs)
    calls = min(10, profile.get("max_calls", 10), profile.get("execution_call_limit", 10), 5 + extra)
    return {
        "limit_cents": cents,
        "required_cents": required,
        "extra_call_cents": max(costs),
        "execution_calls": calls,
        "discussion_calls": min(3, 5 + extra - calls),
    }
