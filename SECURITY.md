# Security Policy

## Supported Versions

| Version | Supported |
| --- | --- |
| `1.0.x` | Yes |

## Deployment & Trust Boundaries

Agentic SDLC Platform is designed as a **local, single-owner development control plane**, not an internet-facing multi-tenant service:

- **Do not expose the local gateway publicly** (`127.0.0.1:4180` / API port) without external authentication, TLS termination, and network isolation.
- **Credential separation**: Provider API keys, GitHub tokens, and operator tokens stay in local `.secrets/*.env` (`chmod 600`), never committed to Git and never mounted into repository execution containers.
- **Sandboxed execution**: Generated code and tests run in disposable, non-root Docker containers without network access, credentials, or Docker socket access.
- **Human governance**: Human plan approval is required before implementation, paid AI calls require explicit acknowledgment, and pull-request merging stays manual by default.

## Reporting a Vulnerability

Please **do not** open a public GitHub issue with vulnerability details, credentials, or exploit payloads.

Instead:
1. Use GitHub's **Private Vulnerability Reporting** ("Security" tab → "Report a vulnerability" / Security Advisories) on the repository once hosted, or contact the maintainer privately.
2. Include a clear description of the boundary affected, steps to reproduce, and any suggested mitigation.
3. Never share real API keys, tokens, or `.secrets/` contents in reports.
