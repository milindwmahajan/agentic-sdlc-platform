"""Provider payload adapters. Routes are configured by the operator, never by ticket text."""

import json
import os
import re

from .models import ticket


def adf_text(node):
    if isinstance(node, str):
        # Jira Cloud issue webhooks can serialize rich text as Jira wiki markup.
        if re.search(r"^h[1-6]\. +", node, re.MULTILINE):
            body = re.sub(r"^# +", "- ", node, flags=re.MULTILINE)
            return re.sub(r"^h([1-6])\. +", lambda m: "#" * int(m[1]) + " ", body, flags=re.MULTILINE)
        return node
    if not isinstance(node, dict):
        return ""
    kind = node.get("type")
    text = node.get("text", "") + "".join(adf_text(c) for c in node.get("content", []))
    if kind == "heading":
        return "\n## " + text.strip() + "\n"
    if kind == "listItem":
        return "- " + text.strip() + "\n"
    if kind in {"paragraph", "bulletList", "orderedList"}:
        return text + "\n"
    return text


class GitHubTickets:
    def publish_approved(self, ticket, marker, labels, reconcile_only=False):
        from ..live.policy import GateError
        from ..live.providers import GitHub

        with GitHub() as gh:
            for page in range(1, 11):
                values = gh.call("GET", f"issues?state=all&per_page=100&page={page}")
                matches = [i for i in values if not i.get("pull_request") and marker in (i.get("body") or "")]
                if matches:
                    issue = matches[0]
                    return {
                        "status": "completed",
                        "number": issue["number"],
                        "url": issue["html_url"],
                        "message": "Existing publication reconciled; no new issue created",
                    }
                if len(values) < 100:
                    break
            else:
                raise GateError("Issue reconciliation exceeded 1000 records; inspect GitHub manually")
            if reconcile_only:
                return {
                    "status": "uncertain",
                    "message": "No matching issue found yet. No second create request was sent; inspect GitHub.",
                }
            issue_body = ticket["body"] + "\n\n" + marker
            if len(issue_body) > 4000:
                return {
                    "status": "failed",
                    "message": "Shorten the ticket below 3900 characters to leave room for publication traceability.",
                }
            # Exactly one write attempt. Ambiguous responses require read-only reconciliation.
            try:
                response = gh.client.post(
                    f"/repos/{gh.repo}/issues",
                    json={"title": ticket["title"], "body": issue_body, "labels": labels},
                )
            except Exception:  # noqa: BLE001 -- ambiguous writes must never be blindly retried
                return {
                    "status": "uncertain",
                    "message": "GitHub creation outcome unconfirmed; reconcile before taking further action.",
                }
            if response.status_code == 403:
                return {
                    "status": "forbidden",
                    "message": "GitHub denied publication (403). Check Issues: write permission, organization approval and rate limits. Approved ticket preserved; direct handoff remains available.",
                }
            if response.status_code != 201:
                return {
                    "status": "uncertain",
                    "message": f"GitHub returned HTTP {response.status_code}; inspect and reconcile before retrying.",
                }
            issue = response.json()
            applied = all(label in [x["name"] for x in issue.get("labels", [])] for label in labels)
            return {
                "status": "completed",
                "number": issue["number"],
                "url": issue["html_url"],
                "message": "Issue published"
                if applied
                else "Issue published, but requested ready label was not applied; apply it manually if desired.",
            }

    def normalize(self, payload, repository):
        issue = payload.get("issue", {})
        if payload.get("repository", {}).get("full_name", "").lower() != repository.lower() or issue.get(
            "pull_request"
        ):
            return None
        if not issue.get("number"):
            return None
        return ticket(
            "github",
            issue["number"],
            f"#{issue['number']}",
            issue.get("title"),
            issue.get("body"),
            [x["name"] for x in issue.get("labels", [])],
            issue.get("html_url", ""),
            issue["updated_at"],
            repository,
            issue.get("state") == "open",
        )


class LinearTickets:
    def normalize(self, payload, repository):
        team = os.environ.get("TICKET_LINEAR_TEAM_ID")
        data = payload.get("data", {})
        if not team or payload.get("type") != "Issue" or data.get("teamId") != team:
            return None
        # Require expanded label names; unresolved label IDs must never start paid work.
        labels = data.get("labels", [])
        mapping = json.loads(os.environ.get("TICKET_LINEAR_LABEL_MAP", "{}"))
        names = [x["name"] for x in labels if isinstance(x, dict)]
        names += [mapping[x] for x in data.get("labelIds", []) if x in mapping]
        return ticket(
            "linear",
            data["id"],
            data["identifier"],
            data.get("title"),
            data.get("description"),
            names,
            data.get("url", payload.get("url", "")),
            data["updatedAt"],
            repository,
            payload.get("action") != "remove"
            and not data.get("archivedAt")
            and not data.get("completedAt")
            and not data.get("canceledAt"),
        )


class JiraTickets:
    def normalize(self, payload, repository):
        project = os.environ.get("TICKET_JIRA_PROJECT_KEY")
        issue = payload.get("issue", {})
        fields = issue.get("fields", {})
        if not project or fields.get("project", {}).get("key") != project:
            return None
        base = os.environ.get("TICKET_JIRA_BASE_URL", "").rstrip("/")
        if not base.startswith("https://") or not issue.get("key"):
            return None
        return ticket(
            "jira",
            issue["id"],
            issue["key"],
            fields.get("summary"),
            adf_text(fields.get("description")),
            fields.get("labels", []),
            base + "/browse/" + issue["key"],
            fields["updated"],
            repository,
            fields.get("status", {}).get("statusCategory", {}).get("key") != "done"
            and payload.get("webhookEvent") != "jira:issue_deleted",
        )


PROVIDERS = {"github": GitHubTickets(), "linear": LinearTickets(), "jira": JiraTickets()}
