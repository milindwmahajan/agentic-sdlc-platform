# Delivery Board validation — December 3, 2026

The dashboard now projects recorded backlog and workflow states into a Delivery Board.
It adds no agent calls, workflow commands, approval bypasses or database migrations.
Live runs are repository-scoped by the existing API; simulations are workspace-wide and labelled.
Each run attempt remains separate, with ticket revision provenance and recorded event history.

## Verification

- Full desktop/mobile Playwright suite: 94 passed, zero skips.
- After the final follow-selection and compact-card refinements: 16 targeted board/health browser tests passed.
- Backend suite with a disposable tmpfs PostgreSQL database: 413 passed, zero skips; one upstream deprecation warning.
- Dashboard production build passed through the Playwright web-server build.
- Deployed checks cover desktop/mobile in light/dark and an actual no-cost Temporal simulation:
  create, wait for the plan gate, explicitly approve, observe repair and verification, acknowledge
  simulated review and observe Demo Complete. This is not a real GitHub publication or merge.
- System doctor: 15 checks passed. Disk remains in the warning range above 2 GiB, below the preferred 5 GiB.

Cases include automatic stage movement, follow-selection scrolling, blockers staying at the last
known stage, merge versus simulation completion, closed-unmerged work, exact backlog selection,
revision visibility, handoff deduplication, read-only board access, stale connection notices,
health status colors, keyboard activation and responsive layout. The existing auth tests remain
part of the full browser and backend suites.

## Local deployment

The dashboard's compiled assets were layered onto the already installed dashboard runtime image
and the dashboard service alone was recreated and health-checked. This avoids rebuilding backend
images or pulling runtime dependencies on the low-disk host. The source Dockerfile remains the
standard reproducible dashboard build path. Existing named volumes and application data were preserved.

Two disposable, unused updater downloads (Ollama zip and Gemini dmg) were removed after checking
that neither was open or mounted, reclaiming about 390 MiB. No installed application, model store,
browser profile, repository, secret, or user media was deleted. The temporary test database was removed.
Ignored logs and screenshots are retained under `.artifacts/diagnostics/delivery-board-*` and
`.artifacts/board-*`.

## Video walkthrough

1. Refresh http://127.0.0.1:4180 and open **Delivery Board**.
2. Select **Simulations · no paid calls** and choose **Create simulation for demo**.
3. Give it a recognizable title; choose the repair scenario and create the simulation.
4. Return to the board, select the simulation filter, and search for its title.
5. Click its card to inspect the history. Use **Open run, approvals & evidence**, review and approve the plan.
6. Return to the simulation board and select the card. Leave **Follow the selected run** checked to track stage changes.
7. Open the run when it awaits review; acknowledge the simulated evidence. Return to see **Demo Complete**.

Fast stages may occur between polls; the durable event history retains them. This is not a
fabricated timed animation. No simulated result claims a real merge. Real work still requires
paid-call authorization, human plan approval, verified evidence and manual GitHub merge.

## Layout and scrolling refinement

The toolbar is compact and explanatory copy is collapsed under **How this board works**.
Stage buttons jump horizontally, arrow controls expose scrolling, and **Hide empty stages**
reduces blank columns without deleting stages or work. Columns have equal bounded heights;
headings and counts sit outside the independently scrolling ticket lists. Two-line card previews
keep the overview compact; full activity and next actions appear in the history panel.

On desktop the nonmodal history panel sits alongside the board. On smaller screens it follows
below the board and is brought into view on selection. Escape closes history and returns keyboard
focus to the selected card. Reduced-motion preferences remain respected by follow scrolling.
Tests verify fixed heading position after scrolling a long column, empty-stage filtering,
stage navigation, keyboard focus restoration and viewport containment.

Final layout verification: 96 desktop/mobile browser tests and 5 deployed browser checks passed,
including the no-cost simulation journey. Production TypeScript/Vite build passed. The six existing
Compose services are healthy after a dashboard-only asset deployment; no paid model calls were used.
Host free space measured 2.07 GiB after deployment (above the blocking gate, still below preferred headroom).
