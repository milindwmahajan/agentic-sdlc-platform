"""Operator-approved model choices. No credentials or arbitrary provider endpoints."""

import json
import os
from pathlib import Path

import httpx

from ..domain import digest
from ..storage import list_custom_models, list_model_endpoints
from .policy import GateError
from .url_policy import validate_endpoint_url

PROVIDER_LABELS = {
    "openai": "OpenAI",
    "anthropic": "Anthropic (Claude)",
    "gemini": "Google Gemini",
    "openai_compatible": "OpenAI-Compatible",
}


def raw_catalog_entries() -> list[dict]:
    path = Path(os.environ.get("LIVE_MODEL_CATALOG", "deploy/model-catalog.json"))
    try:
        entries = json.loads(path.read_text()) if path.exists() else []
    except (OSError, ValueError):
        raise GateError("Model catalog could not be read; fix the operator configuration") from None
    if not isinstance(entries, list) or len(entries) > 40:
        raise GateError("Model catalog must contain at most 40 approved choices")
    endpoints = {ep["id"]: ep for ep in list_model_endpoints()}
    custom_entries = []
    for item in list_custom_models(enabled_only=True):
        entry = {
            "provider": item["provider"],
            "model": item["model"],
            "custom": True,
            "custom_id": item["id"],
            **({"reasoning_effort": item["reasoning_effort"]} if item.get("reasoning_effort") else {}),
            **({"display_label": item["display_label"]} if item.get("display_label") else {}),
        }
        if item.get("endpoint_id"):
            ep = endpoints.get(item["endpoint_id"])
            if not ep:
                continue
            entry["endpoint_id"] = ep["id"]
            entry["base_url"] = validate_endpoint_url(ep["base_url"])
            entry["auth_required"] = ep.get("auth_required", True)
            entry["endpoint_name"] = ep.get("display_name", ep["id"])
        custom_entries.append(entry)
    return list(entries) + custom_entries


def provider_availability_map() -> dict[str, bool]:
    from .models import credential

    availability: dict[str, bool] = {}
    for provider in ("openai", "anthropic", "gemini"):
        try:
            credential(provider)
            availability[provider] = True
        except GateError:
            availability[provider] = False
    for ep in list_model_endpoints():
        slot = ep["id"]
        try:
            credential("openai_compatible", slot=slot, auth_required=ep.get("auth_required", True))
            availability[f"openai_compatible:{slot}"] = True
        except GateError:
            availability[f"openai_compatible:{slot}"] = False
    return availability


def _provider_summaries(availability: dict[str, bool]) -> list[dict]:
    summaries = [
        {"id": p, "label": PROVIDER_LABELS[p], "configured": availability.get(p, False)}
        for p in ("openai", "anthropic", "gemini")
    ]
    for ep in list_model_endpoints():
        slot = ep["id"]
        summaries.append(
            {
                "id": "openai_compatible",
                "endpoint_id": slot,
                "label": ep["display_name"],
                "base_url": ep["base_url"],
                "auth_required": ep.get("auth_required", True),
                "configured": availability.get(f"openai_compatible:{slot}", False),
            }
        )
    return summaries


def model_catalog(provider_availability: dict[str, bool] | None = None, base_config: dict | None = None):
    from .models import PROVIDERS, ROLES, configuration, credential

    config = base_config if base_config is not None else configuration()
    entries = raw_catalog_entries() + list(config["roles"].values())
    allowed_keys = {
        "provider",
        "model",
        "reasoning_effort",
        "endpoint_id",
        "base_url",
        "auth_required",
        "display_label",
        "endpoint_name",
        "custom",
        "custom_id",
    }
    availability = provider_availability if provider_availability is not None else provider_availability_map()
    options = {}
    for entry in entries:
        if not isinstance(entry, dict) or set(entry) - allowed_keys:
            raise GateError("Invalid model catalog entry")
        provider, model = entry.get("provider"), entry.get("model")
        if (
            not isinstance(provider, str)
            or provider not in PROVIDERS
            or not isinstance(model, str)
            or not model.strip()
            or model != model.strip()
            or len(model) > 120
        ):
            raise GateError("Invalid provider or model in catalog")
        effort = entry.get("reasoning_effort")
        if "reasoning_effort" in entry and (
            provider != "openai" or not isinstance(effort, str) or effort not in {"low", "medium", "high"}
        ):
            raise GateError("Unsupported reasoning setting in catalog")
        choice: dict = {"provider": provider, "model": model}
        if effort:
            choice["reasoning_effort"] = effort
        if provider == "openai_compatible":
            if not entry.get("endpoint_id") or not entry.get("base_url"):
                raise GateError("OpenAI-compatible models require a registered endpoint")
            choice["endpoint_id"] = entry["endpoint_id"]
            choice["base_url"] = validate_endpoint_url(entry["base_url"])
            choice["auth_required"] = bool(entry.get("auth_required", True))
        key = digest(choice)[:24]
        if provider_availability is not None:
            avail_key = (
                f"openai_compatible:{choice['endpoint_id']}" if provider == "openai_compatible" else provider
            )
            available = bool(availability.get(avail_key, False))
        else:
            try:
                credential(
                    provider,
                    slot=choice.get("endpoint_id"),
                    auth_required=choice.get("auth_required", True),
                )
                available = True
            except GateError:
                available = False
        option = {"id": key, **choice, "available": available}
        if entry.get("display_label"):
            option["display_label"] = entry["display_label"]
        if entry.get("endpoint_name"):
            option["endpoint_name"] = entry["endpoint_name"]
        if entry.get("custom"):
            option["custom"] = True
            if entry.get("custom_id"):
                option["custom_id"] = entry["custom_id"]
        options.setdefault(key, option)
    return {
        "options": list(options.values()),
        "defaults": {role: digest(config["roles"][role])[:24] for role in ROLES if role in config["roles"]},
        "roles": list(ROLES),
        "providers": _provider_summaries(availability),
        "endpoints": list_model_endpoints(),
        "custom_models": list_custom_models(enabled_only=True),
    }


def resolve_selection(selection, catalog, base_config):
    """Validate server-published IDs, never accept client-provided limits or URLs."""
    if not isinstance(selection, dict) or set(selection) != set(catalog["roles"]):
        raise GateError("Select one approved model for every agent role")
    options = {item["id"]: item for item in catalog["options"]}
    roles = {}
    for role, key in selection.items():
        choice = options.get(key)
        if not choice or not choice["available"]:
            raise GateError("Selected model is unavailable or no longer approved; refresh configuration")
        roles[role] = {
            k: choice[k]
            for k in ("provider", "model", "reasoning_effort", "endpoint_id", "base_url", "auth_required")
            if k in choice
        }
    return {**base_config, "roles": roles, "selection_version": 1}


def validate_run_configuration(config):
    from .models import configuration

    current = configuration()
    if not config.get("selection_version"):
        if config != current:
            raise GateError("Provider or model configuration changed; start a new run for approval")
        return
    if config.get("selection_version") != 1 or {
        k: v for k, v in config.items() if k not in {"roles", "selection_version"}
    } != {k: v for k, v in current.items() if k != "roles"}:
        raise GateError("Execution model policy changed; start a new run for approval")
    catalog = model_catalog()
    selected = {role: digest(choice)[:24] for role, choice in config["roles"].items()}
    if resolve_selection(selected, catalog, current) != config:
        raise GateError("Run configuration differs from approved model choices")


def validate_model_access(config):
    """Read-only account-access check before sending repository context or generating tokens."""
    from .models import PROVIDERS, credential

    seen = set()
    for choice in config["roles"].values():
        provider, model = choice["provider"], choice["model"]
        endpoint_id = choice.get("endpoint_id")
        base_url = choice.get("base_url")
        auth_required = choice.get("auth_required", True)
        dedupe_key = (provider, model, endpoint_id, base_url)
        if dedupe_key in seen:
            continue
        seen.add(dedupe_key)
        adapter = PROVIDERS.get(provider)
        if not adapter or not hasattr(adapter, "check_access"):
            raise GateError(f"Unsupported provider {provider!r} in model configuration")
        key = credential(provider, slot=endpoint_id, auth_required=auth_required)
        try:
            adapter.check_access(model, key, base_url=base_url)
        except httpx.HTTPError:
            raise GateError("Model access check unavailable; no generation was started") from None
