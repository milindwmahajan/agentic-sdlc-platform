"""Operator-approved model choices. No credentials or arbitrary provider endpoints."""

import json
import os
from pathlib import Path

from ..domain import digest
from .policy import GateError


def model_catalog():
    from .models import PROVIDERS, ROLES, configuration, credential

    config = configuration()
    path = Path(os.environ.get("LIVE_MODEL_CATALOG", "deploy/model-catalog.json"))
    try:
        entries = json.loads(path.read_text()) if path.exists() else []
    except (OSError, ValueError):
        raise GateError("Model catalog could not be read; fix the operator configuration") from None
    if not isinstance(entries, list) or len(entries) > 40:
        raise GateError("Model catalog must contain at most 40 approved choices")
    entries += list(config["roles"].values())
    options = {}
    for entry in entries:
        if not isinstance(entry, dict) or set(entry) - {"provider", "model", "reasoning_effort"}:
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
        choice = {"provider": provider, "model": model, **({"reasoning_effort": effort} if effort else {})}
        key = digest(choice)[:24]
        try:
            credential(provider)
            available = True
        except GateError:
            available = False
        options[key] = {"id": key, **choice, "available": available}
    return {
        "options": list(options.values()),
        "defaults": {role: digest(config["roles"][role])[:24] for role in ROLES},
        "roles": list(ROLES),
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
        roles[role] = {k: choice[k] for k in ("provider", "model", "reasoning_effort") if k in choice}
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
    from urllib.parse import quote

    import httpx

    from .models import credential

    seen = set()
    with httpx.Client(timeout=20, follow_redirects=False) as client:
        for choice in config["roles"].values():
            provider, model = choice["provider"], choice["model"]
            if (provider, model) in seen:
                continue
            seen.add((provider, model))
            if provider == "openai":
                url = "https://api.openai.com/v1/models/" + quote(model, safe="")
                headers = {"Authorization": "Bearer " + credential(provider)}
            else:
                url = "https://api.anthropic.com/v1/models/" + quote(model, safe="")
                headers = {"x-api-key": credential(provider), "anthropic-version": "2023-06-01"}
            try:
                response = client.get(url, headers=headers)
            except httpx.HTTPError:
                raise GateError("Model access check unavailable; no generation was started") from None
            if response.status_code != 200:
                raise GateError(
                    f"Selected {provider} model access check failed (HTTP {response.status_code}); no generation was started"
                )
