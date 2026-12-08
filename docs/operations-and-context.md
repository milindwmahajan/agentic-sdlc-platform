# Context retrieval and operations

## Context identity and use

`context_indexes` records one immutable snapshot digest for each repository slug and commit SHA.
`context_chunks` stores documentation chunks and Python AST symbol summaries, source paths/lines,
per-file digests and 128-dimensional pgvector values. SQL queries always constrain repository and commit.
Exact lookup accepts path and qualified symbol (for example `Tasks.create`) and verifies the supplied
snapshot before returning source. Index insertion is atomic and serialized for a repository/commit pair.

Planning and implementation use baseline context; staged edits are separate and labelled uncommitted.
Reviews index the sealed candidate SHA. Every changed file is included even if retrieval ranks it poorly.
The caller must supply the trusted files for the indicated commit; this internal service is not an API for
users to assert arbitrary commit identities. Generated code cannot write to the context database.

Local token-hash vectors are deterministic and free. `SDLC_PAID_EMBEDDINGS=1` optionally reranks retrieved
candidates through OpenAI; it is disabled during release validation. Requests are bounded and cached in
`embedding_requests`. A pending/failed request is not retried automatically; local ranking remains available.
An operator can deliberately clear a failed request to authorize retry, but should inspect provider usage
first because a timeout does not prove the provider did no work. Indexes currently have no automatic
retention policy; include them in storage planning. Retrieval does not guarantee that every relevant file
will rank highly. Agents must return inconclusive when evidence is insufficient.

## Health and disk

The dashboard **System health** view calls `/v1/operations`, reports each component independently and
refreshes every 15 seconds. Individual probe failures return unavailable rather than hiding the whole page
behind a 500 response. Responses never contain provider keys or raw provider exceptions. These local
endpoints are not suitable for public exposure without authentication.

`uv run python scripts/doctor.py` checks physical host disk, Docker/Compose, service health, migration version,
pgvector, Temporal, workers, sandbox readiness and secret ownership/mode. Missing optional webhook secrets
are reported as unconfigured. Webhooks fail closed until configured. Live mode requires `.secrets/live.env`
owned by the current user with no group/other permissions (`chmod 600`).

Build scripts and sandbox verification block below 2 GiB free space; below 5 GiB they warn. Compose exposes
an empty `.artifacts/host-disk` directory read-only to the privileged broker so it can inspect host filesystem
capacity as well as Docker storage. It contains no project files and is never mounted into generated-code
containers. The host doctor remains the authoritative physical-disk check if a different container runtime
reports only virtual disk capacity. Run doctor before invoking raw `docker compose ... --build`; the Docker
CLI itself does not call the Python guard.

## Cleanup and incidents

Verification uses `TemporaryDirectory` and `finally` cleanup for its transfer/execution container and staged
image. Cleanup attempts both resources even when one removal fails, and emits `sandbox_cleanup_failed`.
A crashed host or unavailable daemon cannot guarantee immediate cleanup; inspect diagnostics before retrying.
Only remove resources after confirming no active run uses them:

```sh
docker ps -a --filter label=sdlc.sandbox=true
# Remove an individually inspected inactive container, never an unknown active one:
docker rm -f <confirmed-inactive-container-id>
```

Do not run `docker system prune --volumes` as routine recovery. Build cache can be reclaimed separately when
no builds are active (`docker builder prune`); it is recreatable but subsequent builds may take longer.
Keep configured immutable sandbox images. After a disk incident, run doctor and baseline preflight again.

## Backups and upgrades

Keep a secured PostgreSQL backup before upgrades. For a local backup, write to an ignored location:

```sh
mkdir -p .artifacts/backups
umask 077
docker compose exec -T postgres pg_dump -U sdlc_app -Fc sdlc > .artifacts/backups/sdlc.dump
```

Also back up Temporal persistence and configuration using an operator-reviewed procedure before a production
migration. A platform database dump alone does not restore workflow histories. This release does not claim
an exercised disaster-recovery process or high availability. Validate restores in a separate environment.

Migrations are additive and serialized; version 10 creates context and embedding-cache tables. Existing
runs, tickets, profiles and PR observations remain intact. Existing workflow contexts keep legacy behavior;
new registered-repository runs use context retrieval. Model prompt version changes require new run
configuration rather than silently reusing stale approval evidence.

## Release verification

Use a dedicated disposable database with the pgvector extension installed. The PostgreSQL integration tests
truncate tables and must never target the running product database. Temporal scripts also use this test URL.
All model adapters in automated tests are deterministic mocks; none require provider credentials. See
[the release report](milestone-5-validation.md) for the full command matrix and observed counts.
