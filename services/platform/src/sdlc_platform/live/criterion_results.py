"""Candidate-specific observations. A matching test name is not a semantic proof."""

import re
from pathlib import PurePosixPath


def annotate(request, evidence):
    context = request["context"]
    modules = {
        str(PurePosixPath(path).with_suffix("")).replace("/", ".")
        for path in request["independent_tests"]
        if path not in context["files"]
    }
    for unit in evidence:
        if unit["kind"] != "unit_tests" or unit.get("candidate") != request["candidate"]:
            continue
        cases = unit.pop("criterion_cases", [])
        checks = []
        for number, _ in enumerate(context["criteria"], 1):
            matches = [
                c
                for c in cases
                if c.get("module") in modules
                and re.fullmatch(f"test_ac{number}_[A-Za-z0-9_]+", c.get("test", ""))
            ]
            states = {c["status"] for c in matches}
            status = "missing"
            if matches:
                status = (
                    "failed"
                    if "failed" in states
                    else "skipped"
                    if "skipped" in states
                    else ("passed" if states == {"passed"} and unit["status"] == "passed" else "unverified")
                )
            checks.append({"id": f"AC-{number}", "status": status, "cases": matches})
        unit["criteria_results"] = checks
        unit["criterion_shadow_pass"] = pilot_eligible(evidence, request["candidate"], len(checks))


def pilot_eligible(evidence, candidate, count):
    """Shadow comparison only until owner research and negative controls are complete."""
    units = [e for e in evidence if e["kind"] == "unit_tests" and e.get("candidate") == candidate]
    if not candidate or len(units) != 1 or units[0]["status"] != "passed" or not count:
        return False
    checks = units[0].get("criteria_results", [])
    return len(checks) == count and all(
        c["id"] == f"AC-{i}" and c["status"] == "passed" and c["cases"] for i, c in enumerate(checks, 1)
    )
