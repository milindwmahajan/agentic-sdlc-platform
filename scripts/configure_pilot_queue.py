"""Apply the owner-requested Pilot 01–05 scheduling/dependency correction.

Local API only; revision-bound, resumable, and never approves or starts work.
Run with --apply after reviewing the displayed current revisions.
"""

import argparse
import json
import os
from urllib.request import Request, urlopen

BASE = "http://127.0.0.1:4180/v1"
REPOSITORY = os.environ.get("TICKET_REPOSITORY", "example/task-tracker-pilot")
REASONS = {
    2: "Requires the merged task listing and shared store contract from Pilot 01",
    3: "Requires task retrieval by UUID to verify single-task rename behavior",
    4: "Sequenced after task retrieval and mutation endpoints to preserve shared store contracts",
    5: "Pagination extends GET /tasks list endpoint from Pilot 01",
}


def api(path, body=None):
    request = Request(
        BASE + path,
        data=json.dumps(body).encode() if body is not None else None,
        headers={
            "Content-Type": "application/json",
            "X-SDLC-Client": "local-demo",
            "x-sdlc-repository": REPOSITORY,
            "Origin": "http://127.0.0.1:4180",
        },
    )
    with urlopen(request, timeout=30) as response:
        return json.load(response)


def pilots():
    items = api("/backlog")["items"]
    result = {}
    for n in range(1, 6):
        matches = [
            i
            for i in items
            if i["repository"] == REPOSITORY and i["draft"]["title"].startswith(f"[Pilot {n:02}]")
        ]
        if len(matches) != 1:
            raise RuntimeError(f"Expected exactly one Pilot {n:02}; found {len(matches)}")
        result[n] = matches[0]
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    items = pilots()
    queue = {i["id"]: i for i in api("/epics")["queue"]}
    if queue[items[1]["id"]]["status"] != "merged":
        raise RuntimeError("Pilot 01 must already have a confirmed merge")
    original = {
        k: items[1].get(k) for k in ("revision", "approved_revision", "content_digest", "run_id", "state")
    }
    for n, item in items.items():
        print(f"Pilot {n:02}: revision {item['revision']}, {item['state']} → order {n * 10}")
        if n > 1 and item["state"] != "draft":
            raise RuntimeError("Only the explicitly requested draft tickets may have their scope edited")
    if not args.apply:
        print("Read-only preview. Pass --apply to update through revision-bound APIs.")
        return
    for n in range(1, 6):
        item = pilots()[n]
        if n > 1:
            dependency = pilots()[{2: 1, 3: 2, 4: 3, 5: 1}[n]]
            draft = {
                **item["draft"],
                "blocked_by": [
                    {"item_id": dependency["id"], "revision": dependency["revision"], "reason": REASONS[n]}
                ],
                "dependencies": REASONS[n]
                + (
                    ". Recommended after Pilot 04; Pilot 04 is not a hard prerequisite."
                    if n == 5
                    else ". Confirmed merge of the linked revision required."
                ),
            }
            if draft != item["draft"]:
                item = api(
                    f"/backlog/{item['id']}/commands",
                    {"action": "edit", "expected_revision": item["revision"], "draft": draft},
                )
        priority = "high" if n <= 2 else "low" if n == 5 else "medium"
        if item.get("priority") != priority or item.get("sequence") != n * 10:
            api(
                f"/epics/queue/{item['id']}",
                {
                    "expected_revision": item.get("schedule_revision", 0),
                    "priority": priority,
                    "sequence": n * 10,
                },
            )
    after = pilots()
    assert {k: after[1].get(k) for k in original} == original, "Pilot 01 evidence changed"
    assert all(after[n]["state"] == "draft" for n in range(2, 6))
    print("Applied. Pilot 01 frozen revision and run preserved; Pilot 02–05 remain unapproved drafts.")


if __name__ == "__main__":
    main()
