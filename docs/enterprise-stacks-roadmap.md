# Enterprise Multi-Stack Execution Roadmap (v1.1+)

This roadmap extends SDLC Studio's isolated verification and onboarding pipeline beyond Python (`pytest` + Ruff) and native Node/TypeScript (`node:test`) to enterprise stacks — **.NET 8/9**, **Java 21 + Maven**, **Angular**, full-stack monorepos, and custom organizational runtimes — without weakening any existing safety, determinism, or local deployment guarantees.

## Core Design Principles

1. **Zero bloat on default installs**: Never bundle .NET SDK, JDK, or Angular toolchains into the base `compose.yaml` images. Each stack runtime is an opt-in offline Docker image built only when an operator runs `scripts/build_<stack>_sandbox.py` and referenced by immutable `sha256:...` digest.
2. **No arbitrary shell commands or package scripts**: Test and lint verification continues to use fixed, allowlisted command arrays enforced both in Pydantic schema validation and inside the container harness (`/sdlc-policy.json`).
3. **100% offline execution (`--network none`)**: Sandboxes never receive credentials, host bind mounts, internet access, or the Docker socket (no Testcontainers inside untrusted candidate code).
4. **Preserve Temporal determinism & existing runs**: Historical Python and Node workflows retain exact replay behavior; new capabilities activate via opt-in adapter metadata and additive migrations.
5. **Monorepos via `workspace_root` scoping**: A single GitHub repository can onboard independent frontend/backend targets without rewriting workflow slots, Delivery Board, or Analytics.
6. **Offline unit verification + CI integration convergence**: Offline sandboxes prove unit, component, and contract behavior deterministically (with in-memory fakes for RabbitMQ/DB clients), while GitHub Actions / CI check statuses remain visible on the PR gate for live-broker integration suites prior to human merge.

---

## Milestones

### Milestone A — Pluggable `StackAdapter` Registry & Harness Conformance Suite *(Foundation)*

- Replace scattered `if stack == NODE` conditionals with a declarative `StackAdapter` + `ResourceProfile` registry in `services/platform/src/sdlc_platform/stacks.py`:
  - Identity & runtime env variable (`id`, `display_name`, `image_env_var`)
  - Source/normalizable suffixes, test file detection, test module extraction (`new_tests_collected`)
  - Build/manifest patterns, mandatory `protected_paths`, lint suppression patterns
  - Per-stack `ResourceProfile` (`memory`, `cpus`, `pids_limit`, `tmpfs_size`, `fsize_limit`, `timeout_s`) so compiled toolchains are not killed by `512m` / `128`-PID Python defaults
  - Context indexing hooks (`retrieval.py`) and role/repair prompt bindings (`activities.py`, `task_contracts.py`)
- Expose `GET /v1/repositories/stacks` and drive `Repositories.tsx` dynamically from the backend catalog.
- Ship `scripts/check_stack_harness.py` (7-test conformance contract validating pass, unit failure, regression failure, lint/compile failure, test-tampering/skip rejection, hostile escape containment, and resource profile adherence).

### Milestone B — Enterprise Repo Scale & Monorepo Target Scoping

- **Binary-safe patch-overlay sandbox staging**: Decouple full sandbox staging (immutable commit archive excluding `node_modules`/`bin`/`obj`/`target`/`.git` + small validated AI overlay patch) from the bounded ~100K-char LLM prompt budget so repositories with 300–5,000+ files or binary assets work without overflowing Temporal payloads.
- **Optional `workspace_root` on Repository Profiles (Migration 16)**: Allow `org/app` (`workspace_root="frontend"`, `angular-vitest`) and `org/app` (`workspace_root="backend"`, `dotnet-xunit` or `java-maven-junit`) to onboard cleanly side-by-side with isolated manifests, allowed paths, and sandbox images.

### Milestone C — Opt-In Enterprise Stack Adapters

1. **C1 — `.NET 8/9` (`dotnet-xunit`)**
   - `scripts/build_dotnet_sandbox.py`: Pinned `mcr.microsoft.com/dotnet/sdk` image, offline `dotnet restore --locked-mode --packages /opt/nuget` (BuildKit `--mount=type=secret` for private feeds so zero credentials remain in image layers), manifest SHA-256 pinning.
   - Harness: `dotnet build --no-restore -warnaserror`, optional `dotnet format --verify-no-changes --no-restore`, `dotnet test --no-build --logger trx`, deterministic TRX XML count parser.
   - Protects `*.sln`, `*.csproj`, `Directory.Build.*`, `Directory.Packages.props`, `global.json`, `nuget.config`, `packages.lock.json`.
2. **C2 — `Java 21 + Maven` (`java-maven-junit`)**
   - `scripts/build_java_sandbox.py`: Pinned `eclipse-temurin:21-jdk` + Maven, offline `mvn -B dependency:go-offline -Dmaven.repo.local=/opt/m2`.
   - Harness: `mvn -B -o -Dmaven.repo.local=/opt/m2 test`, deterministic JUnit Surefire XML (`TEST-*.xml`) parser, optional Checkstyle/Spotless checks.
   - Protects `pom.xml`, `**/pom.xml`, `.mvn/**`, `mvnw*`, `checkstyle*.xml`.
3. **C3 — `Angular` (`angular-vitest` / `angular-jest`)**
   - `scripts/build_angular_sandbox.py`: Pinned Node + pre-installed `/opt/deps/node_modules` (`@angular/cli`, `@angular/compiler-cli`, `typescript`, Vitest/Jest).
   - Harness: `ngc --noEmit` (or `ng build --output-path=/tmp/dist`), Vitest/Jest JSON reporter mapped to the standard 3-part evidence payload.
   - Protects `angular.json`, `package.json`, lockfiles, `tsconfig*.json`, `vitest.config.*`, `jest.config.*`.

### Milestone D — Pre-Flight Certification & CI Convergence

- **Repo Doctor fault-injection dry run (0 model tokens)**: Optional pre-flight check proving an in-memory 1-line break triggers a red test failure so false-green runners fail closed.
- **GitHub CI Checks on PR Gate**: Surface GitHub `check-runs` and commit `statuses` (e.g., live RabbitMQ/Postgres integration pipelines) directly in Run Detail / Delivery Board prior to human merge.
- **Declarative Org Extensions (`deploy/stacks.d/*.json`)**: Allow organizations to register custom stacks (Go, Rust, Gradle, Vitest) backed by fixed preset commands and `check_stack_harness.py`-certified runtime images without forking platform code.

---

## 5-Layer Verification & Certification Protocol

| Layer | Purpose | Verification Mechanism |
|---|---|---|
| **1. Harness Contract** | Prove container isolation & exact reporting | `scripts/check_stack_harness.py` (7 mandatory tests) |
| **2. Golden Reference E2E** | Prove plan/code/test/review loop per stack | Temporal golden repository suite per stack |
| **3. Repo Doctor Pre-Flight** | Prove compatibility on real user repo (0 tokens) | Offline baseline + manifest hashes + permission checks |
| **4. Model JSON Readiness** | Prove chosen LLM emits valid stack JSON | Opt-in probe / benchmark on target model |
| **5. Audit & CI Convergence** | Combine offline sandbox & live broker CI | Immutable candidate SHA evidence + GitHub status checks before manual merge |
