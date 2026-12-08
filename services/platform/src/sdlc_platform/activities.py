from temporalio import activity

from .storage import save_snapshot


@activity.defn
async def persist(snapshot: dict) -> None:
    # A projection only: Temporal remains the state authority.
    import asyncio

    await asyncio.to_thread(save_snapshot, snapshot)


@activity.defn
async def simulated_check(request: dict) -> dict:
    kind, scenario = request["kind"], request["scenario"]
    failed = scenario == "repair" and request["cycle"] == 0 and kind == "regression_tests"
    blocked = scenario == "blocked" and kind == "security_review"
    empty = scenario == "empty_tests" and kind == "unit_tests"
    return {
        "kind": kind,
        "candidate": request["candidate"],
        "generation": request["generation"],
        "status": "failed" if failed or blocked else "passed",
        "tests": 0 if empty else (12 if kind == "unit_tests" else 24 if kind == "regression_tests" else None),
        "mode": "simulation",
        "summary": "SIMULATED: "
        + (
            "existing behavior regression detected"
            if failed
            else "authorization boundary finding requires a human"
            if blocked
            else "zero tests collected; gate must reject"
            if empty
            else "fixture check passed; no repository code ran"
        ),
    }
