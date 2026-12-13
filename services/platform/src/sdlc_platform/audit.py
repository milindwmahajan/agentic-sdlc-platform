"""Read-only evidence exports. Integrity checks detect changes against a trusted digest."""

import json
from datetime import UTC, datetime

from fastapi import APIRouter, HTTPException
from fastapi.responses import JSONResponse, Response

from .domain import digest
from .storage import connection

router = APIRouter()


def assemble(state, contexts, governance, observed_at):
    usage = state.get("model_usage", [])
    payload = {
        "schema_version": 1,
        "exported_at": datetime.now(UTC).isoformat(),
        "snapshot_observed_at": observed_at,
        "run": {
            k: state.get(k)
            for k in ("id", "mode", "state", "revision", "repository", "base", "candidate", "recovery_of")
        },
        "requirement": {
            k: state.get(k)
            for k in (
                "title",
                "requirement",
                "criteria",
                "ticket",
                "backlog_item_id",
                "approved_revision",
                "repository_profile",
                "epic",
            )
        },
        "planning": {
            k: state.get(k)
            for k in (
                "model_config",
                "plan",
                "plan_digest",
                "approved_plan",
                "plan_approval",
                "plan_versions",
            )
        },
        "approval_current": bool(
            state.get("approved_plan")
            and state.get("approved_plan") == state.get("plan_digest")
            and (state.get("plan_approval") or {}).get("digest") == state.get("approved_plan")
        ),
        "context_snapshots": contexts,
        "operations": state.get("operations", []),
        "verification": state.get("evidence", []),
        "retry_authorization": state.get("retry_authorization"),
        "prior_reviews": state.get("prior_reviews", []),
        "verification_failures": state.get("verification_failures", []),
        "publication": {
            k: state.get(k)
            for k in (
                "pr",
                "branch",
                "pr_lifecycle",
                "merge_result",
                "merge_policy",
                "task_contract",
                "publication_guard",
            )
        },
        "accounting": {
            "recorded_model_calls": len(usage),
            "recorded_total_tokens": sum((x.get("usage") or {}).get("total_tokens", 0) or 0 for x in usage),
            "calls": usage,
            "spent": state.get("spent"),
        },
        "governance_events": governance,
        "timeline": state.get("events", []),
        "limitations": [
            "Null or absent evidence means not recorded, not passed. Historical actors are not inferred.",
            "Recorded token usage may be incomplete when a provider did not return accounting.",
            "Context indexes describe available commit-bound snapshots, not proof every chunk was supplied to a model.",
            "SHA-256 verifies integrity against a separately trusted digest. It is not a digital signature or proof against a database administrator rewriting history.",
            "PR state is the last recorded observation, not a live GitHub query. Merge remains manual.",
        ],
    }
    return {
        "bundle": payload,
        "integrity": {
            "algorithm": "sha256",
            "canonicalization": "Python json.dumps(sort_keys=True,separators=(',',':'),ensure_ascii=True), UTF-8",
            "digest": digest(payload),
        },
    }


def export(run_id):
    with connection() as c:
        c.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        row = c.execute("SELECT payload,updated_at FROM run_snapshots WHERE id=%s", (run_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Run not found")
        state = row[0]
        pr = c.execute("SELECT payload FROM pr_observations WHERE run_id=%s", (run_id,)).fetchone()
        if pr:
            state["pr_lifecycle"] = pr[0]
        contexts = [
            {
                "repository_id": r[0],
                "commit_sha": r[1],
                "content_digest": r[2],
                "indexed_at": r[3].isoformat(),
            }
            for r in c.execute(
                "SELECT repository_id,commit_sha,content_digest,created_at FROM context_indexes WHERE repository_id=%s AND commit_sha=ANY(%s) ORDER BY commit_sha",
                (state.get("repository"), [s for s in (state.get("base"), state.get("candidate")) if s]),
            )
        ]
        resources = [
            "run:" + run_id,
            "backlog:" + str(state.get("backlog_item_id")),
            "repository:" + str(state.get("repository")),
        ]
        if state.get("backlog_item_id") and state.get("approved_revision"):
            ticket = c.execute(
                "SELECT payload FROM backlog_versions WHERE item_id=%s AND revision=%s",
                (state["backlog_item_id"], state["approved_revision"]),
            ).fetchone()
            if ticket and ticket[0].get("epic_id"):
                epic = c.execute(
                    "SELECT payload FROM epic_versions WHERE id=%s AND revision=%s",
                    (ticket[0]["epic_id"], ticket[0]["epic_revision"]),
                ).fetchone()
                if epic:
                    state["epic"] = epic[0]
                    resources.append("epic:" + ticket[0]["epic_id"])
        events = [
            {"sequence": r[0], "payload": r[1], "previous_digest": r[2], "digest": r[3]}
            for r in c.execute(
                "SELECT sequence,payload,previous_digest,digest FROM governance_events WHERE resource=ANY(%s) ORDER BY sequence",
                (resources,),
            )
        ]
    return assemble(state, contexts, events, row[1].isoformat())


@router.get("/v1/runs/{run_id}/audit-bundle")
def json_bundle(run_id: str):
    return JSONResponse(
        export(run_id), headers={"Content-Disposition": 'attachment; filename="sdlc-audit.json"'}
    )


@router.get("/v1/runs/{run_id}/audit-bundle.md")
def markdown_bundle(run_id: str):
    bundle = export(run_id)
    data = bundle["bundle"]
    text = "# SDLC run audit report\n\n"
    text += "Integrity digest (SHA-256): `" + bundle["integrity"]["digest"] + "`\n\n"
    text += "This report preserves the full machine-readable evidence below. Missing evidence is not a passing result. "
    text += "Plan approval requires a human; final merge is manual.\n\n"
    text += "## Evidence coverage\n\n"
    for label, value in [
        ("Plan approval", data["planning"].get("plan_approval")),
        ("Verification records", data["verification"]),
        ("Context snapshots", data["context_snapshots"]),
        ("Published PR", data["publication"].get("pr")),
    ]:
        text += f"- {label}: {'recorded' if value else 'not recorded'}\n"

    def display(value):
        if value is None:
            return "Not recorded"
        rendered = str(value).replace("\n", " ")
        for character in "\\`*_{}[]<>|":
            rendered = rendered.replace(character, "\\" + character)
        return rendered

    text += "\n## Requirement and repository\n\n"
    for label, value in [
        ("Run", data["run"]["id"]),
        ("State", data["run"]["state"]),
        ("Repository", data["run"]["repository"]),
        ("Baseline commit", data["run"]["base"]),
        ("Candidate commit", data["run"]["candidate"]),
        ("Title", data["requirement"]["title"]),
        ("Requirement", data["requirement"]["requirement"]),
        ("Backlog item", data["requirement"]["backlog_item_id"]),
        ("Approved backlog revision", data["requirement"]["approved_revision"]),
    ]:
        text += f"- **{label}:** {display(value)}\n"
    text += "\n### Acceptance criteria\n\n"
    text += "\n".join("- " + display(c) for c in data["requirement"].get("criteria") or []) or "Not recorded."
    approval = data["planning"].get("plan_approval") or {}
    text += "\n\n## Human plan approval\n\n"
    text += f"- Current approval binding verified: {data['approval_current']}\n"
    for label, value in [
        ("Actor", (approval.get("actor") or {}).get("label")),
        ("Timestamp", approval.get("timestamp")),
        ("Revision", approval.get("revision")),
        ("Plan digest", approval.get("digest")),
    ]:
        text += f"- **{label}:** {display(value)}\n"
    text += "\n## Frozen model selection\n\n"
    roles = (data["planning"].get("model_config") or {}).get("roles", {})
    text += (
        "\n".join(
            f"- {display(role)}: {display(config.get('provider'))} / {display(config.get('model'))}"
            for role, config in roles.items()
        )
        or "Not recorded."
    )
    text += "\n\n## Operation history\n\n"
    for op in data.get("operations", []):
        text += f"- {display(op['id'])} {display(op['activity'])} · {display(op['outcome'])}\n"
    text += "\n\n## Verification and independent reviews\n\n"
    for evidence in data["verification"]:
        text += f"- **{display(evidence.get('kind'))}:** {display(evidence.get('status'))}; tests: {display(evidence.get('tests'))}; candidate: {display(evidence.get('candidate'))}\n"
        text += f"  {display(evidence.get('summary'))}\n"
        for criterion in evidence.get("criteria_results", []):
            text += f"  - {display(criterion['id'])} · {display(criterion['status'])}\n"
    if not data["verification"]:
        text += "Not recorded.\n"
    text += "\n## Context provenance\n\n"
    text += (
        "\n".join(
            f"- Commit {display(c['commit_sha'])}; index digest {display(c['content_digest'])}; indexed {display(c['indexed_at'])}"
            for c in data["context_snapshots"]
        )
        or "Not recorded."
    )
    text += "\n\n## PR publication and merge observation\n\n"
    publication = data["publication"]
    for label, value in [
        ("PR", (publication.get("pr") or {}).get("url")),
        ("PR state", (publication.get("pr_lifecycle") or {}).get("state")),
        ("Merge SHA", (publication.get("pr_lifecycle") or {}).get("merge_commit_sha")),
        ("Publication guard", publication.get("publication_guard")),
    ]:
        text += f"- **{label}:** {display(value)}\n"
    text += "\n## Recorded model accounting\n\n"
    text += f"- Completed call records: {data['accounting']['recorded_model_calls']}\n- Recorded total tokens: {data['accounting']['recorded_total_tokens']}\n"
    text += "\n## Integrity and provenance limitations\n\n" + "\n".join("- " + v for v in data["limitations"])
    # Arbitrary ticket text cannot terminate this fenced JSON block.
    encoded = json.dumps(bundle, indent=2, sort_keys=True)
    fence = "`" * (max((len(part) for part in encoded.split('"') if set(part) == {"`"}), default=2) + 4)
    while fence in encoded:
        fence += "`"
    text += f"\n\n## Complete evidence\n\n{fence}json\n{encoded}\n{fence}\n"
    return Response(
        text,
        media_type="text/markdown",
        headers={"Content-Disposition": 'attachment; filename="sdlc-audit.md"'},
    )
