# Milestone 6: dashboard design system and navigation

The dashboard now uses one semantic token system with persistent light/dark themes. Its desktop shell has a
viewport-height sticky sidebar and an independently scrolling, sticky run list. On screens up to 860px,
navigation becomes a compact horizontally scrollable bar and the workbench becomes a single column.

## Product behavior

- Sidebar buttons open Workflow runs, Backlog, Ticket intake, Repositories, Model configuration,
  Merge configuration or System health. Only one secondary workspace is rendered at a time.
- **Back to Runs** restores the selected run. Live/simulation creation shortcuts remain accessible from
  other workspaces and return to runs before opening their form.
- The top command bar holds the active repository, management shortcut, live/connection status and theme
  toggle. Repository changes after preflight or disable refresh the switcher immediately.
- A single contextual strip distinguishes live and simulated work. Setup failures remain visible inside
  the live-run form rather than requiring a tooltip to understand why creation is disabled.
- Theme preference is saved as `sdlc-theme` in localStorage. A same-origin, CSP-compatible script sets the
  theme before rendering; unavailable storage does not prevent using the toggle.
- Running work is blue/indigo, human gates amber, successful checks/merged PRs emerald, and failures/conflicts
  rose. Status text accompanies color. Animation respects reduced-motion preferences.
- Light-mode amber, emerald and rose **text** shades are darker than their indicator colors where needed
  for AA contrast. Dark primary buttons use a contrast-adjusted indigo; hover text changes to dark ink.
- Numeric information uses tabular figures. SHA/acceptance-criterion identifiers use monospace pills.
  Merged/reviewed workflows show all five progress steps completed.
- Mobile metrics use one compact row; supplementary KPI explanations remain on desktop. Both themes avoid
  document-level horizontal overflow; the mobile navigation bar intentionally scrolls within itself.

Human plan approval, ticket approval, manual merge, provider selection, idempotency and backend gates are
unchanged. Theme settings do not change repository or run permissions. Secondary workspace forms still use
explicit save/approval actions; navigation is not an implicit save.

## Verification

- Full backend suite: **362 passed, zero skips** against disposable PostgreSQL.
- Full browser suite: **78 passed** (39 desktop and 39 mobile), including all 68 pre-existing cases.
- Additional deployed-browser suite: **4 passed**, covering desktop/mobile in light/dark mode against the
  actual Docker Compose app. It reads existing runs and health, without starting paid work.
- Production TypeScript/Vite build passes; Ruff lint and format checks pass.
- Doctor: **12/12 checks pass**. Six Compose services healthy. Host disk remains in the warning band
  below 5 GiB; database volumes and runtime images were preserved.
- Secret audit and `git diff --check` pass. Changes are committed locally on `main`, without a remote push.

New automated coverage checks persistence and keyboard activation of theme switching; single-workspace
navigation and selection retention; sidebar geometry; internal run scrolling; desktop/mobile overflow;
reduced-motion behavior; completed merge progress; and WCAG AA text-token contrast in both themes.
This token-level check is not a claim of a comprehensive external accessibility certification.

## Screenshots and visual inspection

The deployed app was captured at 1440 × 1000 and 390 × 844. All four images were visually inspected for
spacing, hierarchy, typography, contrast, sidebar coverage and viewport fit. No mock data was inserted into
the running product. The existing merged `/version` run is selected for a consistent visual comparison.

- [Desktop, light](../.artifacts/m6-desktop-light.png)
- [Desktop, dark](../.artifacts/m6-desktop-dark.png)
- [Mobile, light](../.artifacts/m6-mobile-light.png)
- [Mobile, dark](../.artifacts/m6-mobile-dark.png)

Screenshots and raw logs remain in ignored `.artifacts/`; they are local deliverables, not committed assets.
Logs: `.artifacts/diagnostics/m6-{browser,live-browser,pytest,deploy}.log` and `m6-doctor.json`.

## Exact files changed

- `apps/dashboard/src/main.tsx`: interactive shell, exclusive workspace state, theme toggle and progress semantics.
- `apps/dashboard/src/style.css`: replaces the layered legacy styles with semantic tokens and responsive layouts.
- `apps/dashboard/src/Repositories.tsx`: compact switcher/workspace modes and registry refresh notification.
- `apps/dashboard/src/PRLifecycle.tsx`: state-aware merged/conflict callouts.
- `apps/dashboard/index.html`: early external theme initialization.
- `apps/dashboard/public/theme-init.js`: storage-safe initial theme selection.
- `apps/dashboard/tests/design-system.spec.ts`: five additional test cases, each run on desktop/mobile.
- `apps/dashboard/playwright.live.config.ts`: separate deployed visual test configuration.
- `apps/dashboard/visual/deployed.spec.ts`: four real deployment screenshot/health checks.
- `README.md`: navigation to this design and validation report.
- `docs/milestone-6-design-system.md`: this report.

## Reproduce

```sh
cd apps/dashboard
npm run build
npx playwright test
# Requires the running local Compose deployment:
npx playwright test --config playwright.live.config.ts
cd ../..
uv run python scripts/doctor.py
```

Backend verification requires `TICKET_TEST_DATABASE_URL` pointing at a disposable pgvector database;
fixtures truncate data. Never use the application database for those tests. The browser configurations
currently use installed macOS Google Chrome, as documented in the preceding milestone.

## Dropdown styling follow-up

All eight dropdown locations now use `src/Select.tsx`: active repository, provider, model,
backlog drafting session, intake mode, default merge policy, per-run merge policy and simulation scenario.
The shared native control reserves arrow space, standardizes height/padding, exposes the full selected
text on hover, and applies consistent hover/focus/disabled styling in both themes. Forced-colors mode
restores the system arrow. Native menus retain keyboard, screen-reader and mobile behavior; the operating
system still controls its popup presentation. Repository options show the unique `owner/repo` instead of
repeating display name, slug and readiness in the same narrow field.

Validation: production build and all 78 browser tests passed. Four additional live screenshot inspections
at 1440px/390px in light/dark mode confirmed repository/model control alignment and no page overflow.
Screenshots: `.artifacts/dropdowns-{1440,390}-{light,dark}.png`. No paid calls or configuration writes.

## Studio logo and icon follow-up

Added an original vector identity: an indigo rounded-square S drawn as a connected workflow, with an
emerald endpoint. `public/brand/sdlc-mark.svg` serves both the sidebar logo and browser favicon.
`src/Icon.tsx` supplies a coordinated line-icon family for navigation, the local workspace badge,
light/dark toggles and the empty/loading state. Icons are decorative (`aria-hidden`) beside existing
accessible text labels. No third-party icon dependency or external image request is introduced.

Production build and all 78 browser tests passed. Live logo loading, SVG favicon delivery and viewport
fit were checked at 1440px/390px in both themes, with screenshots visually inspected under
`.artifacts/branding-{1440,390}-{light,dark}.png`. No paid model calls were used.
