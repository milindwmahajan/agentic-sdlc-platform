"""Worker-side provider discovery and explicit JSON compatibility probe activities."""

import httpx
from temporalio import activity

from .models import PROVIDERS, ModelRequest, credential
from .policy import GateError
from .url_policy import validate_endpoint_url


@activity.defn(name="live_probe_provider")
def live_probe_provider(request: dict) -> dict:
    action = request.get("action", "discover")
    provider = request.get("provider", "")
    endpoint_id = request.get("endpoint_id")
    base_url = validate_endpoint_url(request["base_url"]) if request.get("base_url") else None
    auth_required = bool(request.get("auth_required", True))
    adapter = PROVIDERS.get(provider)
    if not adapter:
        return {"ok": False, "error": f"Unsupported provider {provider!r}"}
    try:
        key = credential(provider, slot=endpoint_id, auth_required=auth_required)
        if action == "check":
            model = request.get("model", "")
            if not model:
                return {"ok": False, "error": "Select a model ID to verify"}
            adapter.check_access(model, key, base_url=base_url)
            return {"ok": True, "provider": provider, "model": model, "message": "Access verified (0 tokens)"}
        models_list = adapter.list_models(key, base_url=base_url)
        return {"ok": True, "provider": provider, "endpoint_id": endpoint_id, "models": models_list}
    except (GateError, httpx.HTTPError) as exc:
        return {"ok": False, "error": str(exc) if isinstance(exc, GateError) else "Provider unreachable"}


@activity.defn(name="live_probe_model_json")
def live_probe_model_json(request: dict) -> dict:
    if not request.get("confirmed"):
        return {"ok": False, "error": "Explicit paid probe confirmation is required"}
    provider = request.get("provider", "")
    model = request.get("model", "")
    endpoint_id = request.get("endpoint_id")
    base_url = validate_endpoint_url(request["base_url"]) if request.get("base_url") else None
    auth_required = bool(request.get("auth_required", True))
    reasoning_effort = request.get("reasoning_effort")
    adapter = PROVIDERS.get(provider)
    if not adapter or not model:
        return {"ok": False, "error": "Select a valid provider and model ID"}
    try:
        key = credential(provider, slot=endpoint_id, auth_required=auth_required)
        from ..operations import require_disk
        from .ledger import limits

        if limits():
            raise GateError("Paid probes are disabled with cumulative budgets. Use the access check.")
        require_disk()
        result = adapter.generate(
            ModelRequest(
                model=model,
                system='You are a JSON probe. Return only JSON: {"ok": true}',
                user='{"ping": true}',
                max_output_tokens=64,
                reasoning_effort=reasoning_effort,
                base_url=base_url,
            ),
            key,
        )
        return {
            "ok": True,
            "provider": provider,
            "model": result.model,
            "usage": result.usage,
            "message": f"JSON compatibility verified for {result.model}",
        }
    except (GateError, httpx.HTTPError, KeyError, IndexError, TypeError, ValueError) as exc:
        msg = str(exc) if isinstance(exc, GateError) else "Model failed JSON compatibility check"
        return {"ok": False, "error": msg}
