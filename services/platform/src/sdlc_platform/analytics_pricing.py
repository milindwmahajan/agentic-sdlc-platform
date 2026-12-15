"""Standard direct-API text inference reference rates, checked 2026-12-11."""

import re

# USD per million ordinary input, output, and cached input tokens.
# developers.openai.com/api/docs/pricing, platform.claude.com/docs/en/about-claude/pricing,
# ai.google.dev/gemini-api/docs/pricing and Google's Gemini 3.5 Flash-Lite model card.
RATES = {
    "openai": {
        "gpt-6.2-sol": (2, 10, 0.10),
        "gpt-5.4": (2.5, 15, 0.25),
        "gpt-5.4-mini": (0.75, 4.5, 0.075),
        "gpt-4.1": (2, 8, 0.5),
        "gpt-4.1-mini": (0.4, 1.6, 0.1),
        "gpt-4o-mini": (0.15, 0.6, 0.075),
    },
    "anthropic": {
        "claude-opus-5-5": (4, 20, 0.2),
        "claude-sonnet-5-5": (2, 10, 0.1),
        "claude-opus-4-6": (5, 25, 0.5),
        "claude-sonnet-4-6": (3, 15, 0.3),
        "claude-haiku-4-5": (1, 5, 0.1),
    },
    "gemini": {
        "gemini-3.5-flash-lite": (0.30, 2.5, 0.03),
        "gemini-2.5-flash": (0.30, 2.5, 0.03),
        "gemini-2.5-pro": (1.25, 10, 0.125),
    },
}


RATE_VERSION = "2026-12-11"
# Explicit direct-provider snapshots only. Never rewrite the provider request.
SNAPSHOTS = {("openai", "gpt-5.4-2026-03-05"): "gpt-5.4"}


def price_id(provider, model):
    return SNAPSHOTS.get((provider, model), model)


def estimate_call(record, *, unknown_write_tier=None):
    provider = record.get("provider")
    # Preserve estimates on older records. Only explicit aliases authorize new spending.
    model = price_id(provider, record.get("model") or "")
    model = re.sub(r"-(?:\d{4}-\d{2}-\d{2}|\d{8})$", "", model)
    rates = RATES.get(provider, {}).get(model)
    if not rates:
        return None
    usage = record.get("usage") or {}
    inputs, outputs, total = (usage.get(k) for k in ("input_tokens", "output_tokens", "total_tokens"))
    if any(type(n) is not int or n < 0 for n in (inputs, outputs, total)):
        return None
    raw = usage.get("provider_usage") or {}
    base, output, cached = rates
    short_writes = long_writes = 0
    if provider == "openai":
        detail = raw.get("prompt_tokens_details") or raw.get("input_tokens_details") or {}
        reads = detail.get("cached_tokens", 0)
        writes = detail.get("cache_write_tokens_details") or {}
        short_writes = writes.get("ttl_30m_tokens", 0)
        long_writes = writes.get("ttl_12h_tokens", 0)
        created = detail.get("cache_write_tokens", 0)
        long_multiplier = 2.5
        if model in {"gpt-5.4", "gpt-6.2-sol"} and inputs > 272000:
            base, output, cached = 2 * base, 1.5 * output, 2 * cached
    elif provider == "anthropic":
        reads = raw.get("cache_read_input_tokens", 0)
        writes = raw.get("cache_creation") or {}
        short_writes = writes.get("ephemeral_5m_input_tokens", 0)
        long_writes = writes.get("ephemeral_1h_input_tokens", 0)
        created = raw.get("cache_creation_input_tokens", 0)
        long_multiplier = 2
    else:
        reads = raw.get("cachedContentTokenCount", 0)
        thoughts = raw.get("thoughtsTokenCount", 0)
        if type(thoughts) is not int or thoughts < 0:
            return None
        outputs += thoughts
        created = 0
        long_multiplier = 1
        if model == "gemini-2.5-pro" and inputs > 200000:
            base, output, cached = 2.5, 15, 0.25
    if any(type(n) is not int or n < 0 for n in (reads, created, short_writes, long_writes)):
        return None
    if provider == "openai" and unknown_write_tier and created > short_writes + long_writes:
        missing = created - short_writes - long_writes
        if unknown_write_tier == "short":
            short_writes += missing
        else:
            long_writes += missing
    if inputs + outputs != total or reads + created > inputs or created != short_writes + long_writes:
        return None
    ordinary = inputs - reads - created
    return (
        ordinary * base
        + reads * cached
        + short_writes * base * 1.25
        + long_writes * base * long_multiplier
        + outputs * output
    ) / 1_000_000


def run_cost(run):
    """Return a complete run estimate or None when any call is unaccounted for."""
    usage = run.get("model_usage") or []
    expected = run.get("spent", 0) + run.get("discussion_spent", 0)
    if not usage or run.get("reserved") or len(usage) < expected:
        return None
    prices = [estimate_call(record) for record in usage]
    return None if None in prices else sum(prices)


def recorded_cost_range(run):
    """Bound recorded usage only. Never assign a price to unreported calls."""
    records = run.get("model_usage") or []
    bounds = []
    for tier in ("short", "long"):
        prices = [estimate_call(record, unknown_write_tier=tier) for record in records]
        if not prices or None in prices:
            return None
        bounds.append(sum(prices))
    return bounds
