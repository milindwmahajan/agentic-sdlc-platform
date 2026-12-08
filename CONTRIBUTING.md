# Contributing to Agentic SDLC Platform

Thank you for your interest in contributing! Please read this guide before opening a pull request.

## Prerequisites

- **Python** `3.12` (or `3.13`) and [`uv`](https://docs.astral.sh/uv/)
- **Node.js** `22` and `npm`
- **Docker** (for running the Compose stack, pgvector test database, and isolated sandboxes)

## Local Setup & Verification

1. **Install dependencies**:
   ```sh
   uv sync --frozen
   cd apps/dashboard && npm ci && cd ../..
   ```

2. **Run security, lint, and format checks**:
   ```sh
   uv run python scripts/audit_secrets.py
   uv run ruff check .
   uv run ruff format --check .
   ```

3. **Run backend tests** (use a disposable pgvector PostgreSQL database; tests truncate tables):
   ```sh
   TICKET_TEST_DATABASE_URL=postgresql://... uv run pytest -q
   ```

4. **Build and test the dashboard UI** (desktop + mobile Playwright suite):
   ```sh
   cd apps/dashboard
   npm run build
   npx playwright test
   ```

## Architectural & Governance Invariants

All contributions must preserve the platform's core safety boundaries (see [ARCHITECTURE.md](ARCHITECTURE.md)):

- **Human approval gates**: Never bypass human plan approval, ticket approval, or explicit paid-call consent checkboxes.
- **Manual merge default**: Keep pull request merging manual by default; policy-gated auto-merge must remain strictly opt-in and verified against fresh GitHub checks.
- **Sandbox isolation**: Repository execution containers must remain non-root with no network access, no provider/GitHub credentials, and no Docker socket access.
- **UI & accessibility**: Preserve WCAG AA contrast across light and dark themes, avoid horizontal document overflow on mobile (`390×844`) through ultrawide (`3440×1440`) viewports, and keep `prefers-reduced-motion` intact.
- **No secrets or personal paths**: Never commit `.secrets/`, `.env*`, `.artifacts/`, tokens, or machine-specific paths. Always run `uv run python scripts/audit_secrets.py` before committing.
