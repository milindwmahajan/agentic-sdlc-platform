# Studio spending limits

The optional shared budget is cumulative for a Studio PostgreSQL database. It applies alongside repository run limits. With all three settings absent, the previous run-level behavior continues. Existing uncapped usage is outside this ledger.

## Activation

Finish in-flight work before changing limits. Set whole US cents in the root Compose .env or shell used to launch **both** API and live worker. An example for an isolated trial follows.

```dotenv
SDLC_BUDGET_CENTS=2000
SDLC_PROJECT_BUDGET_CENTS=1800
SDLC_EPIC_BUDGET_CENTS=1500
```

Only the first setting is required. Zero pauses new paid work. Each optional limit applies to each corresponding repository or epic. Standalone calls consume the shared budget. Review the resolved settings on every replica. Use the same environment for standalone CLI work. A process outside this configuration or another client using the key can still generate charges. Set provider-side limits where possible.

Recreate the services with the live overlay and check System health. Verify both the configured ceiling and remaining balance before approving a charge. Disabling and re-enabling limits preserves entries. Raising the ceiling extends the same balance. Changing limits requires a coordinated rollout. Never delete rows to start a new trial.

## Admission and recovery

A database lock serializes reservations and settlement. The worker releases the lock before contacting a provider. Every call reserves independently, so an epic can stop between stages. The workflow also checks its remaining call slots. Studio prices known direct endpoints using its reference rate table. A conservative request allowance includes UTF-8 content, schema, framing, cache writes, long contexts and output. Reference rates expire after 90 days for capped calls. Review the rates when renewing them. Provider invoices remain authoritative.

Capped mode disables paid JSON probes, paid embeddings, standalone eval dispatch without a durable job, and unpriced or custom endpoints. Free access checks remain available. A rejected output with reported usage still spends budget. Transport failures and unpriced responses keep their hold. A model mismatch or overrun blocks further admission. Duplicate operations are refused.

If a reservation persists, first confirm the worker is finished. Match the operation to its Temporal activity or backlog job, confirm the outcome with the provider and retain evidence. Check unresolved entries with a read-only database query.

```sql
SELECT operation, created_at, provider, model, role, held, settled, disputed
FROM model_spend WHERE settled IS NULL OR disputed ORDER BY created_at;
```

Amounts are millionths of a US dollar. Do not automatically clear uncertain reservations. There is no dashboard override. Pause paid work and preserve the ledger during rollback. Older builds cannot enforce this shared budget.
