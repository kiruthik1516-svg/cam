# SENTINEL Operator Dashboard — UI/UX, Design-System & Frontend Engineering Audit

**Scope:** `facial-recognition-dashboard/` (Next.js 16.3.0, React 19, Tailwind 4, `@base-ui/react`, Lucide, `@tanstack/react-query` 5, Recharts 3)
**Date:** 2026-12-08
**Status:** Audit only. No source files were modified.
**Audience:** The team that will execute the fixes in follow-up prompts (engineering + whoever owns operator UX).

---

## 0. Method and limits (read this first)

- **Static code audit.** I read the app shell, providers, WebSocket client, shared primitives, error boundaries, the live wall, alerts, forensic search, dedup/merge, analytics, hazard, evidence player, auth, and global CSS, and ran pattern counts across `app/`, `components/`, `lib/`. About 27.7k lines of TS/TSX exist; I read roughly a third line-by-line and sampled the rest by grep. The giant files I only sampled are `cctv-persons-tab.tsx` (2.1k), `cctv-audit-panel.tsx` (2.0k), `settings-modal.tsx`, `access-control-panel.tsx`, `roi-studio.tsx`, `system-tab.tsx`, `asset-flow-tab.tsx`, `attendance-tab.tsx`, `operational-visits-tab.tsx`. **Findings about those are pattern-level, not exhaustive.**
- **Nothing was rendered.** No screenshots, no axe/Lighthouse, no live WebSocket session. Contrast ratios below are **estimates computed from the OKLCH tokens** (for near-neutral greys, relative luminance ≈ L³). Confirm with a real tool before using them as pass/fail evidence.
- **The named skills are not installed** in this environment (`ui-ux-pro-max`, `frontend-design`, `impeccable`, `web-design-guidelines`, `react-best-practices` are absent from the skill list). I applied the same disciplines manually; the findings are mine, not skill output.
- **Next.js 16 caveat.** `AGENTS.md` warns that Next 16 differs from common knowledge and tells you to read `node_modules/next/dist/docs/` first. I did not read those docs. Every Next-specific recommendation below (proxy/auth, caching, routing) is **to be verified against that folder before implementation.**
- The previous automated audit in `audit_results/uiux_audit_report.json` is an empty failed run (login `waitForURL` timeout, 2026-11-16), and `e2e/smoke.spec.ts` skips the authenticated flow unless `E2E_PASSWORD` is set. **There is effectively no automated UI regression net today.**

### Key counts (grep over `app/ components/ lib/`)

| Signal | Count | Why it matters |
|---|---|---|
| Text smaller than 12px (`text-[9px]` 53, `[10px]` 372, `[11px]` 203) | **628** | Unreadable at control-room viewing distance |
| Hard-coded palette classes (`amber-*` 280, `emerald-*` 281, `rose/red-*` 80, `sky/blue/cyan/violet/indigo/orange-*` 213) | **~854** | Bypasses the semantic tokens that already exist in `globals.css` |
| `aria-label` | 22 (vs 265 `<Button>` + 67 `<button>`) | Icon-only controls unnamed |
| `aria-live` / `role="alert"` / `role="status"` | **0** | Screen readers and assistive tech never hear alerts |
| `prefers-reduced-motion` / `motion-reduce` | **0** | 30 `animate-pulse`, 8 `animate-ping`, 28 `animate-spin` run unconditionally |
| `alert()` / `confirm()` calls | **17 / 13** | Blocking native dialogs for errors and destructive actions; no toast system |
| `Skeleton` usage | **0** | `shimmer` keyframe is defined in `globals.css` but unused |
| `React.memo` | **0** | Nothing is memoised on a high-frequency telemetry screen |
| `tabIndex` / `role="button"` | **0 / 0** | Clickable `<div>`s are not keyboard-reachable |
| Sentry `captureException` calls | **0** | Sentry is initialised but error boundaries never report to it |
| `backdrop-blur` | 81 | GPU cost layered over live video |
| `refetchInterval` + `setInterval` data polling | 19 + 4 | Polling runs alongside WebSockets |
| Native `<select>` | 40 | Inconsistent with the `ui/select` primitive |

---

## 1. Executive scorecard

| Area | Score | Justification |
|---|---|---|
| **Visual Design** | **6 / 10** | A good dark base exists: OKLCH neutral surfaces, semantic `success/warning/info/destructive` tokens, Geist + Geist Mono, mono numerals on KPIs. It is undermined by ~854 hard-coded colour classes, per-panel accent hues (violet, cyan, sky, emerald, amber, rose) with no meaning, emoji used as iconography, 628 sub-12px text uses, and inconsistent card chrome. |
| **Operator Ergonomics** | **4 / 10** | The wall is dense and fullscreen-capable, which is good. But offline cameras vanish from it, fullscreen hides every alert, 14 tabs sit behind 4 workspaces plus a Live/Archive switch with no URL state (no deep links, no multi-monitor), and the destructive flows are one click. |
| **Real-Time UX** | **3 / 10** | The WebSocket client has backoff and an `online` listener, but **connection state is never shown to the operator**, system health **fails open to "green"**, "Zero Active Alerts" shows when the fetch fails, and the WebSocket→cache writes target query keys nobody reads. |
| **Accessibility** | **3 / 10** | No live regions, no reduced-motion, hover-only popovers, clickable divs, about 18 unlabelled icon buttons, `title=` as the only label (128 uses), tiny text, colour-only health dot below `xl`. Login form is correctly labelled; that is the high point. |
| **React / Next.js Architecture** | **5 / 10** | Positives: `ignoreBuildErrors:false`, Zod + adapters at the API edge, typed query hooks, per-tab error boundaries. Negatives: 8 files over 1,000 lines, two duplicated `AlertCard`/ack implementations, two `ErrorBoundary` classes, the whole app as one `'use client'` page with `useState` tabs, no `memo`, localStorage auth guard in an effect, dead cache writes, and polling duplicated with sockets. |

**Overall:** the bones are good and fixable. The biggest risk is not ugliness; it is that **the UI can tell an operator "all clear" when the system is blind**. Fix P0-1 through P0-4 before any visual work.

---

## 2. Critical issues (P0 — fix immediately)

Line numbers are from the files as read on 2026-12-08.

### P0-1 — The UI fails open: health defaults to green, errors read as "all clear", connection state is invisible
- `components/dashboard/top-nav.tsx:240-243` — `health` falls back to `'green'` when `kpis` is missing, loading or errored. If the KPI API or socket dies, the header shows **Nominal**. The camera count shows `—/—` but health is the thing operators scan.
- `components/dashboard/top-nav.tsx:358` — the health **label is `hidden xl:inline`**, so below 1280px health is a coloured dot only.
- `components/dashboard/tabs/alerts-and-detections-tab.tsx:453-458` — when `alerts` is empty (including query **error**: only `isLoading` is read, never `isError`) the panel shows a green check, "Zero Active Alerts… within normal tolerance". Same gap in the wall's `AlertSidebar` (`alerts-tab.tsx:155-216`: no loading, error, or empty state at all).
- `lib/api/websockets.ts:54-81` — `ReconnectingSocket` tracks `readyState` internally but **nothing exposes connect/reconnect/stale state to the UI** (grep for `reconnect|disconnected|navigator.onLine` in `components/` and `app/`: no hits).
- **Fix direction:** a `useConnectionStatus()` store (per socket: `connecting | live | reconnecting(n) | down`, plus `lastMessageAt`). Header shows **LIVE / RECONNECTING 3 / STALE 42 s** and dims or hatches data panels when stale. Health becomes `unknown` (grey, `?`) when the source is missing. Every query-backed list gets an explicit error state with Retry. Never render an all-clear from `data ?? []`.

### P0-2 — The wall silently drops offline and degraded cameras
- `components/dashboard/tabs/alerts-tab.tsx:2286-2294` — `onlineCameras = streamableCameras.filter(status === 'online')`; the grid (`2421-2422`) renders only those. A camera that goes offline **disappears from the wall** and the layout reflows, which is a blind spot with no visual trace.
- The tile has `degraded` and offline styling (`374-380`) but never receives those states. The offline style is `bg-black/60 text-white/40` at 9px (≈3.7:1 by my estimate): the **most important state is the least visible**.
- `alerts-tab.tsx:304-311` — on stream `onError` a tile quietly flips from MJPEG to 800 ms snapshot polling (`250-256`), then to "Stream unavailable". The operator is never told a feed degraded; a frozen frame can pass as live.
- **Fix direction:** keep a **fixed slot per camera**. Offline = hatched tile, camera name, "OFFLINE 00:12:41", last-good-frame thumbnail, Retry. Degraded/snapshot-fallback = amber "SNAPSHOT / LOW FPS" badge. Show frame age. Keep layout stable.

### P0-3 — No critical-alert surface in fullscreen, and the live-alert banner only appears in Archive mode
- `components/dashboard/dashboard.tsx:252-256` — fullscreen DVR (`isDvrActive`) **removes the TopNav**, so KPIs, health and alert count disappear.
- `alerts-tab.tsx:2437` and `2390` — the Priority Alerts sidebar renders only when `!isFullscreen`. **In fullscreen there is nowhere for an alert to appear.**
- `dashboard.tsx:196-207, 259` — the floating "Live Security Alert" banner is gated to `mode === 'archive'`. In Live mode on another tab there is no interrupt. It holds **one** alert (`setLiveSentryAlert` overwrites), has no `role="alert"`/`aria-live`, no sound, no ack, and `animate-ping` runs forever.
- **Fix direction:** an always-mounted alert layer (also in fullscreen): a thin top strip with the unacked critical count and a stacked toast queue (newest-on-top, severity-sorted, capped, each with Ack / View). `role="alert"` for critical, `role="status"` for the rest. Optional audio cue with a mute toggle and per-severity rules.

### P0-4 — Acknowledgement is unreliable and can show a false "acknowledged"
- `alerts-tab.tsx:165-182` — the optimistic update targets query key `['alerts']`, but the data lives under `['alerts', mode, selectedBatchId]` (`158-160`). `getQueryData(['alerts'])` returns `undefined`; `setQueryData(['alerts'], [])` writes an orphan entry and **`onError` "rolls back" to `[]`**. The optimistic path is effectively dead.
- The UI shows "Acknowledged" from `ackedLocal` state (`163, 184-191`), which is **never reverted on failure**. If the POST fails, the alert looks handled but is not. `alerts-and-detections-tab.tsx:182, 213-227` has the same issue (it has no `onError` at all).
- Two near-identical implementations exist: `AlertCard` (`alerts-tab.tsx:83`) and `AlertItemCard` (`alerts-and-detections-tab.tsx:63`).
- No who/when/notes on ack, no bulk ack, no escalate, no "false positive" disposition. Summary counts only critical+high (`alerts-and-detections-tab.tsx:229-230`).
- **Fix direction:** one `useAcknowledgeAlert()` hook using `onMutate` against all `['alerts', …]` caches via `setQueriesData`, rollback with a visible error toast, and drop `ackedLocal`. One shared `<AlertCard>`. Add disposition (Confirmed / False positive / Escalated) + optional note.

### P0-5 — Identity merge is one click, irreversible, and made without seeing faces
- `components/dashboard/tabs/profiles-tab.tsx:360-362` — `mergeProfiles(aId, bId, aId)`: **profile A always survives**; the operator cannot choose the survivor. `421-430`: the "Merge Profiles" button fires immediately, no confirm, no preview, no undo.
- `profiles-tab.tsx:404-405` — the dedup row renders `FaceTile tone={avatarTone}` with **no image**: a gradient + initials. Operators merge two *enrolled* identities by name and a percentage only.
- `components/dashboard/suggestions-panel.tsx:320-331, 451-474` — "Auto-Merge N High-Confidence Duplicates" and "Auto-Assign N" run the whole batch with **no confirmation, no list of affected pairs, no dry-run**, with thresholds (≥0.80) buried in server logic. Per-row merge (`306-318`) is also single-click.
- `profiles-tab.tsx:615-624` — bulk assign loops `await assignUnregisteredSubject` sequentially with no try/catch; one failure aborts mid-way with a partial result and no report.
- Errors surface as `alert()` (13 calls in this file; 4 in `cctv-persons-tab.tsx:366,395,421,458`).
- Positive: `handlePurgeNoise` (`626-653`) already does a dry-run → count → confirm. That pattern should be the standard.
- **Fix direction:** a **MergeReviewDialog**: two columns (keep | merge-away) with real best-quality crops (3–5 each), similarity as a number *and* a band, shared sightings, cameras/time overlap, enrolment dates, an explicit "keep this one" radio, a type-to-confirm for enrolled profiles, a 10-second **Undo** toast backed by a server-side soft merge, and an audit-log note. Batch actions open a dry-run list with per-pair checkboxes.

### P0-6 — Forensic search returns no visual evidence
- `lib/types.ts:231-239` — `ForensicMatch` has **no thumbnail, crop, bbox, or detection id** (only name, role, similarity, lastSeen, camera, tone).
- `forensic-tab.tsx:970-981` — candidates are a native `<select>` of text rows; `988-990` — the hero is `FaceTile tone=…` (synthetic). **The probe is never shown beside the match.** The one thing forensic review needs, probe-vs-candidate crops, is absent from the results.
- `forensic-tab.tsx:30-33` — `formatPercentage` guesses units with `val > 1`. A cosine of exactly 1.0, or a 0–100 value of 0.8 (%), prints wrong. Two unit conventions already live in the codebase (`ConfidenceMeter` assumes 0–100).
- `forensic-tab.tsx:141` vs `150` — `toLocalDatetimeString` uses **browser local time** while `getRangeDates` uses **IST** via `toLocalInput`. On any workstation not in IST, "Snap Time Window" and presets disagree, and the backend receives naive strings (`903-904`) it must guess the zone of. **Evidence-grade tooling cannot have ambiguous time.**
- `forensic-tab.tsx:1099-1103` — the movement timeline places events at `i/(n-1)` (**equal spacing, not time-proportional**), which misrepresents dwell and gaps.
- `forensic.ts:7` supports `threshold`, `ageRange`, `wearingMask`, `wearingGlasses`; the UI exposes none of them.
- **Fix direction:** extend the API/type with `cropUrl`, `bbox`, `detectionId`, `eventId`, `cameraId`, `capturedAt`, `modelVersion`. Results become a ranked grid/table: rank, crop, probe thumbnail pinned at left, score with band (≥0.80 Strong / 0.65–0.80 Possible / <0.65 Weak, **thresholds from the server, not hard-coded**), camera, time (IST, tabular), "Open clip", "Compare". Normalise units once in the adapter. Make the whole form IST-explicit (`+05:30`) with a visible TZ chip.

### P0-7 — WebSocket → React Query sync is largely dead, over-fires, and tears itself down
- `dashboard.tsx:209` — `setQueryData(['face-logs'], …)` and `216` `['unknown-captures']`: **no `useQuery` uses these keys**. Real keys are `['face-logs', mode, batchId]`, `['face-logs','live']`, `['face-logs','archive',…]`. The pushed data lands in orphan caches. The only effective WS action is `invalidateQueries(['alerts'])` (`224`, `226`), which refetches via REST; the "live" ledger is in practice a **3 s poll** (`alerts-tab.tsx:1967-1971`).
- `dashboard.tsx:236-241` — every KPI tick invalidates **four** keys, un-throttled, on top of `refetchInterval` polls (19 of them, e.g. `analytics-tab.tsx:120,600,684`, `alerts-tab.tsx:161,552,559`).
- `dashboard.tsx:248` — effect deps `[queryClient, mode]`: **toggling Live/Archive closes and reopens all three sockets**, losing events during the gap. `mode` is only needed in the alert handler; it should be read from a ref.
- Asset/attendance/hazard/visits tabs bypass React Query entirely with `useEffect + setInterval` (`asset-flow-tab.tsx:97`, `attendance-tab.tsx:123`, `hazard-shield-tab.tsx:126`, `operational-visits-tab.tsx:137`) and swallow errors (`hazard-shield-tab.tsx:~105-115`: `res.ok` false → silently keeps stale data, `.catch(() => {})` on cameras).
- `lib/api/websockets.ts:6` and `config.ts:48` — the auth token is sent as `?token=` in the WebSocket URL (the code comment says same-origin requests also carry an HttpOnly cookie). Query-string tokens land in proxy/server logs and history. Prefer the cookie or a short-lived one-time ticket.
- **Fix direction:** one `useRealtime()` provider mounted once, owning sockets for the life of the session. It writes into the **canonical keys** (a `queryKeys` factory), throttles invalidation (`requestAnimationFrame`/250 ms trailing), and reads `mode` from a ref. Remove `refetchInterval` where a socket covers the data; keep a slow safety poll (30–60 s) as a heartbeat check. Migrate the four hand-rolled polling tabs to `useQuery`.

### P0-8 — Error handling is not widget-granular, is silent, and uses blocking dialogs
- Boundaries exist **per tab only** (`dashboard.tsx:366-412`), not per widget. A throwing chart takes down the whole tab. The brief's "granular boundary per widget" is not what ships.
- Two different `ErrorBoundary` classes: `components/error-boundary.tsx` (full-page, "Reload Dashboard" = `window.location.reload()` at `:38`) and `components/ui/error-boundary.tsx` (inline). The inline one's "Try again" (`:40`) re-renders the same crashing tree with no `resetKeys`, so it can loop. Neither calls `Sentry.captureException` (0 uses), while `sentry.client.config.ts` sets `tracesSampleRate: 1` (100% in production).
- The fallback shows raw `error.message` to operators (`ui/error-boundary.tsx:38`).
- 17 `alert()` and 13 `confirm()` calls; there is no toast component in `package.json`.
- A `loading.tsx`/`error.tsx`/`not-found.tsx` is absent from `app/`.
- **Fix direction:** one `<WidgetBoundary name="…" resetKeys={[…]}>` with an inline fallback sized to the widget (keeps layout), a "Retry this panel" button, collapsed technical details, `Sentry.captureException` with `widget` tag, and an `onReset` that invalidates the widget's queries. Wrap each Card/chart/feed tile. Add a toast system (e.g. `sonner`) and a `useConfirm()` dialog; ban `alert/confirm` via ESLint `no-alert`.

### P0-9 — Keyboard and assistive-tech baseline is missing on the core operator surfaces
- Clickable divs with no role, `tabIndex` or key handler: camera tiles (`alerts-tab.tsx:2147-2154`), forensic dropzone (`forensic-tab.tsx:73-87`; its file input is `hidden`, i.e. `display:none`, so it is unreachable by keyboard), SVG graph nodes (`1071-1076`), timeline dots (`1106-1111`), event-log rows (`1142-1148`).
- `top-nav.tsx:63` — the model-version "tooltip" is `group-hover:block` only; invisible to keyboard and touch.
- `top-nav.tsx:284-299, 305-330` — workspace and mode switches are plain buttons with no `aria-pressed`/`aria-current`; `hoi-evidence-player-modal.tsx:~190-220` view tabs are buttons, not `role="tab"`.
- `hoi-evidence-player-modal.tsx:289-295` — the Play button's title says **"Pause (Space)"**, but there is no key handler in that file (only `alerts-tab.tsx:1515` and `cctv-persons-tab.tsx:1920` register keys). Advertised shortcuts that do not exist erode trust.
- Same file `225-241` — `<video>` has `controls={false}`, custom controls only, **no `onError`**: a failed clip is a blank 420px black box with live-looking controls.
- Icon-only buttons rely on `title` (128 uses) and 18 `size="icon*"` buttons lack `aria-label` (e.g. logout `top-nav.tsx:180-187`, settings `365-376`, dismiss `suggestions-panel.tsx:152-160`).
- `FaceTile` (`shared.tsx:49`) sets `aria-hidden` on a container whose `<img>` has meaningful `alt`: contradictory.
- `select-none` on 23 containers, including the entire Alerts & Detections tab (`alerts-and-detections-tab.tsx:356`) and the wall (`alerts-tab.tsx:2022`): **operators cannot select/copy camera IDs, event IDs, or names** for tickets and radio calls.
- No `<h1>`, no skip link, no `aria-live` anywhere.
- **Fix direction:** see §6 Quick wins for the mechanical ones; use real `<button>`/`<a>` for tiles; roving-tabindex for the grid; `aria-live="polite"` region for toast/notification text; focus-visible ring on every interactive element via the shared `Button` recipe; remove `select-none` except on controls.

---

## 3. High-priority UX and visual upgrades (P1)

### 3.1 Information density and layout
1. **Header is two rows of chrome before any content** (`top-nav.tsx:252-387` + tab bar `dashboard.tsx:315-355`) and the wall then subtracts a magic `118px` (`alerts-tab.tsx:2350, 2363`). Consolidate to **one 40–44px command bar**: brand · workspace · Live/Archive · KPI strip · connection · user. Move Export and Settings into a menu. Replace the `118px` constant with a CSS variable or flex layout.
2. **Main padding is `p-4 lg:p-6` with `mx-auto` and no max width** on most tabs, while Alerts & Detections uses `max-w-[1720px]`. On 2560–3840px monitors content is either stretched or leaves large dead margins. Define two page shells: `Fluid` (wall, tables; uses width) and `Reading` (settings/forms; `max-w-screen-xl`).
3. **Four KPI cards on Alerts & Detections** (`alerts-and-detections-tab.tsx:358-426`) spend a row of height on numbers already in the header. Replace with a 32px inline stat strip; give the saved height to the ledger.
4. **Max-heights in pixels** (`max-h-[720px]` `alerts-tab.tsx:205`, `max-h-[760px]` `alerts-and-detections-tab.tsx:448`, `h-64` `alerts-tab.tsx:2169`) leave blank space on tall monitors and clip on short ones. Use flex + `min-h-0` + container-based sizing.
5. **Card chrome is not one recipe**: `Card gap-0 py-0` + `CardHeader border-b py-3` + `SectionHeading` (analytics, dedup) vs `border-border/60 bg-card/60 backdrop-blur-sm` (KPI cards) vs `border-violet-500/30 bg-gradient-to-b from-violet-500/5…` (suggestions) vs `border-border/80 bg-card/80` (ledger). Create one `<Panel title actions status>` and delete the variants.
6. **Rainbow accents with no semantics**: cyan (ledger, focus, snapshot), violet (suggestions), sky (similarity low), emerald (healthy/recognised/“Live”), amber (warning/Export/unknown/archive/lock), rose (live/PPE missing). Same colour means different things on adjacent screens. See §4 for a strict mapping.
7. **Emoji as UI**: workspace icons 🛡️🏢📦🔍 (`top-nav.tsx:192-197`), PPE ❌ and item icons (`shared.tsx:105-127`), species 🐀🐍🦅 (`hazard-shield-tab.tsx:~78`), tooltips ⏰🟢🟡 (`analytics-tab.tsx:205-208`), 🔒⚡ (`forensic-tab.tsx:870`). Emoji render differently per OS, cannot be recoloured for contrast, and look unfinished. Replace with Lucide icons plus text.
8. **Jargon labels**: "415 Parity" (`dashboard.tsx:111`), "Skeletal Sniper Snapshot", "3K Video Stream" (`hoi-evidence-player-modal.tsx`), "Smart Action Suggestions", "Vision Operations OS". Use operator language ("Peak-contact frame", "Full-resolution clip").
9. **Typography**: 628 uses below 12px; `font-mono` on 485 elements, including prose labels. Set a type scale (§4) with 12px floor for operator text; reserve mono for IDs, timestamps, scores, and counts.

### 3.2 Live feeds and alerts
1. **Alert fatigue**: every alert is a card of equal weight and pulsing red dots appear in at least five places (`dashboard.tsx:262-266`, `top-nav.tsx:350`, `alerts-tab.tsx:365, 2027`, `alerts-and-detections-tab.tsx:436`). Also **red is used for "LIVE"** (`alerts-tab.tsx:361, 2027`) and for security alerts, so the signal is diluted. Reserve red+motion for *unacknowledged critical only*; make LIVE a calm neutral/green indicator.
2. **Triage ordering**: sort by (unacked, severity, time); group repeats by subject+camera ("Subject X · 7 sightings · 12 min"); show age ("00:42 ago", tabular) and an SLA timer for critical.
3. **Ack workflow**: see P0-4. Add keyboard shortcuts (A = ack selected, J/K = next/prev), an "Ack all low" bulk action, and a visible "acked by <user> at <time>".
4. **Live ledger**: `alerts-tab.tsx:2213-2263` uses a full `<Table>`; row insertions at the top shift everything under the operator's cursor. Add "pause on hover / click to freeze", a "N new" pill instead of auto-insert while scrolled, and fixed row height.
5. **Camera tiles**: `CCTVTimestamp` (`alerts-tab.tsx:220-229`) draws the **browser clock** labelled "IST" on every tile (one interval per tile). That is not frame time and can mislead evidence review. Show the stream's own timestamp when available and label the source; share one clock.
6. **Hover overlay "Focus Camera"** (`alerts-tab.tsx:2157-2162`) covers the video on every mouse-over and flickers over a wall. Replace with an unobtrusive corner button and double-click-to-focus.
7. **Stream load**: each tile opens its own MJPEG (`initialLive={true}`, `2154`). With N cameras that is N concurrent long-lived connections; add per-tile visibility pausing (`IntersectionObserver`/`document.hidden`), a global "max live tiles" cap with auto-fallback to substream, and a stream-health indicator (fps, frame age).
8. **Mode coupling**: two competing effects (`dashboard.tsx:163-169` and `mode-context.tsx` `setWorkspace('audit') → setMode('archive')`) force Archive ⇒ Audit workspace and Live ⇒ Sentry. In practice **the Live Sentry workspace is unreachable while in Archive mode**. Decide one source of truth (mode derived from workspace, or vice versa).

### 3.3 Forensic search and identity merge (beyond P0-5/6)
1. **Layout**: left form + right results is right; results need *comparison*: pinned probe, selected candidate large, thumbnails strip, with a bbox overlay on the source frame. Use a consistent crop box (e.g. 1:1 for faces, `object-cover` with `object-position` from the face centre) to avoid stretched crops.
2. **States**: empty (`925-931`) says "Upload a probe image…" but offers no action; no-match (`949-955`) has an unused `mb-6` and no guidance. Give each state a next step: "Widen time window to 7d", "Lower threshold to 0.55", "Try another probe". Error state (`941-947`) has no Retry button.
3. **Form ergonomics**: no Enter-to-submit, no keyboard operation of the vector dropdown (custom listbox with no `role`, `aria-expanded`, arrow keys, `aria-activedescendant`), `datetime-local` inputs at 10px (`847, 859`), "Reset Filters" with no confirm even though it clears probe and results. Use `ui/select`/combobox and a `<form onSubmit>`.
4. **Dropzone**: `scale-[1.02]` on drag (`forensic-tab.tsx:84`) shifts layout (see §5); accept only validated types and size with inline error; show detected face count/quality *before* searching; show "no face found" as a first-class state.
5. **Merge suggestions** (`suggestions-panel.tsx`): `SimilarityMeter` thresholds `0.80/0.72` are hard-coded (`74-85`); text is 9–10px; the collapse/refresh/dismiss buttons are icon-only with `title`. Unify score communication with one `<ScoreChip value band>` used by forensic, dedup, suggestions, and alert cards.
6. **Dismiss is local state** (`suggestions-panel.tsx:246, 350-352`): dismissed suggestions return on reload. Persist per-user server-side so two operators do not re-review the same pair.
7. **Notification** (`287-290`): `setTimeout` without cleanup, no `aria-live`, no persistence; replace with the shared toast.

### 3.4 Charts and analytics
1. **"Footfall Heatmap"** (`analytics-tab.tsx:~163`) is a stacked **bar chart**, not a heatmap. Either rename ("Hourly detections") or build a true day × hour heatmap (which is what operators want for shift planning).
2. **Colours are hex literals** (`analytics-tab.tsx:61-63, 215, 222, 629`) rather than the `--chart-*` tokens already defined. "Unknown" is amber (= warning elsewhere) — unknown people are not a warning.
3. **Charts remount on every width change**: `key={\`footfall-${containerWidth}\`}` (`182`, `617`) plus a hand-rolled `ResizeObserver` (`87`) duplicates what `ResponsiveContainer` does; every resize re-animates and flashes. Use `ResponsiveContainer width="100%"` and set `isAnimationActive={false}` for live series.
4. **Live series jank**: `refetchInterval: 5000` on each chart (`120, 600, 684`) replaces the dataset every 5 s; combined with animations this causes visible redraw. Update in place, disable animation, keep the Y-axis domain stable (`domain={[0, 'dataMax']}` with headroom) to avoid rescaling jumps.
5. **Axis clarity**: 24 X-axis ticks at 10px with `interval={0}` (`184-195`); no Y-axis unit label; legend at 12px; tooltip `labelFormatter` prints "Time: HH:00 – HH:59 IST (Local Camera Clock)", which is long and decorated with emoji. Show tick every 3 h on narrow, unit in the axis title, and a compact tooltip.
6. **Pie for gender** (`617-646`) with a placeholder grey ring when empty: three categories fit a stacked 100% bar better and read faster; the empty ring is misleading (looks like data). Show a clear "No data in range" empty state.
7. **Filtering ergonomics**: date selection uses a multi-date picker with start-of-day/end-of-day logic computed in **browser local time** (`analytics-tab.tsx:~104-115`) while the display zone is IST; same TZ risk as forensic. Add quick ranges (Today / 24 h / 7 d / Shift) and show the active range in the chart header.
8. **Responsiveness**: there is no breakpoint above `lg`; add a `wall` density (see §4) for ≥2560px and a compact layout <1024px (cards stack; tables become key-value rows).

### 3.5 Polish and resilience
- **Loading**: no skeletons anywhere (0 `Skeleton`); loading = spinner text ("Loading live alerts…", "Measuring chart viewport…"). Add skeleton rows/tiles with fixed dimensions so content does not jump on arrival.
- **Optimistic UI**: only `ackMutation` attempts it (broken, P0-4). Candidates: ack, dismiss suggestion, camera toggle (`alerts-tab.tsx:2307-2329` waits for two invalidations), rename, assign.
- **Stale data**: no "updated 4 s ago" indicator; `staleTime: 30_000` default (`providers.tsx:26`) is fine for slow data but contradicts the "live" polls. Show last-updated per widget and desaturate when older than 2× its interval.
- **Auth guard**: `providers.tsx:13-20` checks `localStorage` in `useEffect` then `window.location.href = '/login'`, so the dashboard **renders and fires API calls (401s) before redirect**, and a full page reload follows. `auth-context.tsx:27-28` initial state is `role:'admin'` until the storage sync effect runs, so privileged controls flash for a frame. Do guard server-side (proxy/cookie, per Next 16 docs) and default to `viewer`/`isLoaded:false`.
- **URL state**: `app/page.tsx` is a 5-line wrapper; all navigation is `useState`. No deep links, no back button, no shareable forensic result, and **a control room cannot put the wall on monitor 1 and forensics on monitor 2 in two windows**. Move workspace/tab/filters into route segments + search params.
- **Housekeeping**: `layout.tsx:21` `generator: 'v0.app'` leftover; `package.json` name is `my-project`; `pnpm-workspace`/Sentry `tracesSampleRate: 1`.

---

## 4. Design-system and token recommendations (P2)

Tailored to a 24/7 dim-room control room. Principle: **one meaning per colour; never colour alone; motion is a scarce resource.**

### 4.1 Semantic status ladder (replace ad-hoc amber/emerald/rose/cyan/violet)

| Token | Meaning | Use | Motion | Notes |
|---|---|---|---|---|
| `--critical` | Needs a human **now** (blacklist hit, PPE critical, intrusion, feed lost on critical zone) | Unacked critical alert, header count, tile border | Single slow pulse (≤1 Hz) **only while unacknowledged** | The only red on screen |
| `--high` | Needs attention soon (watchlist, repeated violation) | High alerts | None | Orange, clearly distinct from critical |
| `--warning` | Degraded but working (low FPS, snapshot fallback, stale > 2×) | Camera degraded, stale data | None | Amber |
| `--ok` | Healthy/nominal | Online, ack'd, recognised | None | Green; low chroma so a wall of it does not glare |
| `--info` | Neutral highlight/selection/links | Selected candidate, focus, LIVE chip | None | Blue |
| `--offline` / `--stale` | No data (hatched/diagonal pattern + icon) | Offline tile, unknown health, lost socket | None | Neutral grey + pattern, **not** dim text |
| `--ai` (optional) | Model-generated suggestion | Suggestions panel only | None | Violet; keep to one place |

Also define `-fg` (text), `-bg` (8–12% tint), `-border` (30%), `-solid` for each, and compute each pair to ≥4.5:1 for text ≥12px (≥3:1 for UI graphics). Add colour-blind-safe redundancy: every status has an **icon shape** (`octagon-alert`, `triangle-alert`, `circle-check`, `circle-slash`, `wifi-off`) and a **text label**.

Proposed CSS (add to `globals.css`, keep OKLCH; values are starting points to validate with a contrast tool):

```css
:root {
  --critical: oklch(0.66 0.22 25);      --critical-bg: oklch(0.66 0.22 25 / .14);
  --high:     oklch(0.74 0.17 55);      --high-bg:     oklch(0.74 0.17 55 / .14);
  --warning:  oklch(0.82 0.15 85);      --warning-bg:  oklch(0.82 0.15 85 / .14);
  --ok:       oklch(0.74 0.13 152);     --ok-bg:       oklch(0.74 0.13 152 / .12);
  --info:     oklch(0.72 0.12 240);     --info-bg:     oklch(0.72 0.12 240 / .14);
  --offline:  oklch(0.62 0.015 264);    --offline-bg:  oklch(0.62 0.015 264 / .12);
}
@utility num { font-variant-numeric: tabular-nums slashed-zero; font-feature-settings: "tnum","zero"; }
@utility hatch { background-image: repeating-linear-gradient(135deg, transparent 0 6px, color-mix(in oklch, var(--offline) 18%, transparent) 6px 7px); }
```

Migration rule: ESLint/grep gate that fails on `(bg|text|border|ring)-(amber|emerald|rose|red|sky|cyan|violet|indigo|orange|blue)-\d+` outside `components/ui`.

### 4.2 Standard `<StatusBadge>`
- API: `<StatusBadge level="critical|high|warning|ok|info|offline" icon? label size="sm|md" pulse?>`.
- Always **icon + label**. Height 20 (sm) / 24 (md), 12px text, 6px radius (not `rounded-4xl` pills — the current `Badge` is a pill, `badge.tsx:8`), 1px border at 30% + 12% tint fill.
- One component replaces `StatusBadge`, `RoleBadge`, `PpeBadge`, severity chips, camera status chips, health dot (`shared.tsx:78-127`, `alerts-tab.tsx:115-126`, `top-nav.tsx:94-113`, tile status `374-383`).
- `PpeBadge`: "Hardhat ✓ / ✗ / not evaluated" with icons, not emoji.
- Provide `<ScoreChip value band>` for similarity/confidence with `role="meter"`, `aria-valuenow`, tabular numerals, and server-supplied thresholds.

### 4.3 Typography
- Families: keep Geist Sans (UI) and Geist Mono (IDs, timestamps, scores, counts).
- Scale (px): `micro 11 / uppercase +0.04em` (labels only, ≤2 words), `caption 12`, `body 13`, `ui 14`, `title 16`, `kpi 24`, `wall-kpi 40`. **Floor 12px for anything an operator must read**; 11px only for uppercase micro-labels.
- All numerals that update or compare get `.num` (tabular + slashed-zero). Geist Mono digits are already fixed-width, so the gap is **sans-rendered numbers** (badge counts, table cells, `SimilarityMeter` in `suggestions-panel.tsx:88`). Apply `.num` on `<td>` for numeric columns, right-aligned.
- Timestamps: one formatter, fixed width, `HH:mm:ss` + optional date, **always with zone chip** (IST) and a hover that shows ISO with offset.

### 4.4 Spacing, density and layout
- 4px base grid; tokens `--space-1…8`. Control heights: 24 (compact), 28 (default), 32 (comfortable), 40 (touch). Current UI mixes `h-6 h-7 h-8 h-9` ad hoc.
- Three density modes via `data-density` on `<html>`: `comfortable` (laptops), `compact` (default control-room desktop), `wall` (≥2560px: root font-size ×1.15–1.25, 12→14px floor). Persist per-workstation.
- One `<Panel>` recipe: 1px `--border`, 8px radius, header 36px with title (13px/600), optional count, status, and actions; body padding 12. No gradients, no per-panel accent borders, **no `backdrop-blur` over video** (81 uses → keep ≤5, header only).
- Grid: 12-col for dashboards; fluid for wall.

### 4.5 Motion
- Allowed: (1) unacked-critical pulse, (2) value-change flash (150 ms background tint, no layout change), (3) skeleton shimmer, (4) 120–180 ms enter/exit for toasts/drawers.
- Everything else off. Wrap in `@media (prefers-reduced-motion: reduce)` and a user setting "Reduce motion". Remove `scale-[1.02]` (`forensic-tab.tsx:84`), `scale-110` on SVG groups (`1074`), `hover:scale-105` on every face (`shared.tsx:55`), glow shadows (`forensic-tab.tsx:910`), `animate-ping` banners.

### 4.6 Component and a11y standards
- Wrap `Button` with a required `aria-label` when `size` starts with `icon` (TypeScript discriminated props). Wrap `Tooltip` for icon controls (keyboard-accessible, not `title`).
- Focus: 2px `--ring` + 2px offset on every interactive element; no `outline-none` without a replacement (27 uses of `outline-none`, 4 with no ring at all).
- One `Select`/`Combobox` (kill 40 native `<select>`s or style them consistently).
- `Dialog` with focus trap and return focus (already from base-ui), `ConfirmDialog` (`variant="destructive"`, optional type-to-confirm), `Toast` region (`aria-live`), `EmptyState`, `ErrorState`, `Skeleton`, `StaleOverlay`.
- Keyboard map documented in a `?` overlay: `g w` workspace, `1-9` tabs, `A` ack, `J/K` navigate, `F` fullscreen, `/` search, `Esc` close.

---

## 5. Layout-shift and re-render hazards on live telemetry

| Hazard | Where | Fix |
|---|---|---|
| KPI strip width changes as values change (`—/—` → `12/16`, `1,234`) | `top-nav.tsx:336-362` | Fixed `min-w` per slot + `.num`; render skeleton of equal width |
| Alert-count badge pops in/out (`absolute -right-1.5 -top-1.5`) | `top-nav.tsx:137-141` | Reserve space, render `0` quietly |
| New rows prepend into the ledger and push content under the pointer | `alerts-tab.tsx:2229-2262`, `alerts-and-detections-tab.tsx` | Freeze on hover/scroll; "N new" pill; fixed row height |
| Floating banner mounts with `slide-in-from-bottom` and `animate-ping` | `dashboard.tsx:260` | Reserved toast region; reduced-motion safe |
| Dropzone grows on drag (`scale-[1.02]`) | `forensic-tab.tsx:84` | Border/colour change only |
| Charts remount (`key=containerWidth`) and re-animate each resize | `analytics-tab.tsx:182, 617` | `ResponsiveContainer width="100%"`, `isAnimationActive={false}` |
| Whole-list invalidation each tick; 0 `React.memo` | `dashboard.tsx:236-241`; list rows in `alerts-tab.tsx`, `profiles-tab.tsx` | Throttle; `memo` row components; stable keys; `select` to narrow subscriptions; virtualise lists >200 rows |
| `CCTVTimestamp` runs one `setInterval` per tile | `alerts-tab.tsx:220-229` | One shared clock context/`useSyncExternalStore` |
| 81 `backdrop-blur` surfaces over video | across | Remove except the header |
| Base64 JPEGs inline in JSON for thumbnails (`shared.tsx:34-38`), `images.unoptimized` (`next.config.mjs`) and 27 raw `<img>` | lists | Serve crops by URL (cacheable, `loading="lazy"`, `decoding="async"`, width/height set), keep MJPEG as `<img>` |

---

## 6. Phased implementation roadmap

Each item is sized to be one follow-up prompt. IDs map to findings above.

### Phase A — Quick wins (< 1 day each, low risk)
- [ ] **A1** Health fails open → `unknown` state and visible label at all widths (`top-nav.tsx:240-243, 358`). *(P0-1)*
- [ ] **A2** Add `isError`/empty/loading states + Retry to `AlertSidebar` and Alerts & Detections; remove the "Zero Active Alerts" claim on error (`alerts-tab.tsx:195-216`, `alerts-and-detections-tab.tsx:449-458`). *(P0-1)*
- [ ] **A3** Fix ack: use `setQueriesData` on `['alerts']` prefix, rollback + error message, drop `ackedLocal`; add `onError` to the second tab (`alerts-tab.tsx:165-191`, `alerts-and-detections-tab.tsx:213-227`). *(P0-4)*
- [ ] **A4** Stop the socket teardown on mode change: move `mode` to a ref in `dashboard.tsx:188-248`; correct cache keys or delete the dead `setQueryData` calls (`209, 216`). *(P0-7)*
- [ ] **A5** Show offline/degraded cameras on the wall as hatched placeholder tiles rather than filtering them out (`alerts-tab.tsx:2286-2294`). *(P0-2)*
- [ ] **A6** Keep alerts reachable in fullscreen: a minimal top strip with unacked-critical count + latest alert (`dashboard.tsx:252-256`, `alerts-tab.tsx:2437`). *(P0-3)*
- [ ] **A7** Remove `select-none` from data containers (23 uses); keep on controls only. *(P0-9)*
- [ ] **A8** Add `aria-label` to the 18 icon-only buttons; `aria-pressed`/`aria-current` on workspace/mode switches; make the version tooltip focusable. *(P0-9)*
- [ ] **A9** Add `prefers-reduced-motion` guard in `globals.css`; remove `scale` on drag/hover and `animate-ping` banner. *(§4.5)*
- [ ] **A10** Fix forensic time zone: replace `toLocalDatetimeString` with the IST helper and send offset-qualified strings (`forensic-tab.tsx:141, 342-396, 903-904`). *(P0-6)*
- [ ] **A11** Remove the misleading "Space" tooltip or implement it; add `onError` + visible error to the `<video>` (`hoi-evidence-player-modal.tsx:225-241, 289-295`). *(P0-9)*
- [ ] **A12** Add confirm (minimum: native `ConfirmDialog` with pair names) to Merge Profiles, Auto-Merge, Auto-Assign (`profiles-tab.tsx:421-430`, `suggestions-panel.tsx:451-474`). *(P0-5 interim)*
- [ ] **A13** `.num` utility; apply to table numeric cells, badges, `SimilarityMeter`. *(§4.3)*
- [ ] **A14** Housekeeping: `generator: 'v0.app'`, package name, Sentry `tracesSampleRate` to ~0.1.
- [ ] **A15** ESLint: add `no-alert`, `@typescript-eslint/no-explicit-any` as error for new code, and a custom rule/grep gate for raw palette classes.

### Phase B — Core refactor
- [ ] **B1** `queryKeys` factory + single `RealtimeProvider` (sockets, connection state store, throttled invalidation); remove redundant `refetchInterval`s; migrate asset/attendance/hazard/visits tabs to `useQuery`. *(P0-1, P0-7)*
- [ ] **B2** Connection/staleness UI: header LIVE/RECONNECTING/STALE chip, per-widget "updated Ns ago", stale overlay. *(P0-1)*
- [ ] **B3** `AlertsProvider` + shared `<AlertCard>` + toast queue + triage list (sort, group, SLA, disposition + note, bulk ack, keyboard). Delete the duplicate card/ack code. *(P0-3, P0-4)*
- [ ] **B4** Toast system + `useConfirm()`; replace all 17 `alert()` and 13 `confirm()` calls. *(P0-8)*
- [ ] **B5** `<WidgetBoundary>` (resetKeys, Sentry, inline fallback) wrapped around every Panel/chart/tile; merge the two boundary classes; add `app/error.tsx`, `loading.tsx`, `not-found.tsx`. *(P0-8)*
- [ ] **B6** Design tokens + `<Panel>`, `<StatusBadge>`, `<ScoreChip>`, `<EmptyState>`, `<ErrorState>`, `<Skeleton>`; migrate the ~854 hard-coded colour classes tab-by-tab (start with Alerts, Forensic, Profiles). *(§4)*
- [ ] **B7** Forensic redesign: extend API/type with crops/bbox/ids, ranked results with pinned probe, compare view, threshold control, unit normalisation, real time-proportional timeline, keyboard-accessible graph. Requires a **backend contract change**. *(P0-6)*
- [ ] **B8** Merge review: `MergeReviewDialog` with side-by-side crops, survivor choice, type-to-confirm, undo window (server soft-merge), batch dry-run list, audit-log entry. Requires **backend support for undo/dry-run**. *(P0-5)*
- [ ] **B9** Routing and URL state: route per workspace/tab, filters in search params, shareable forensic links, multi-window support; server-side auth guard replacing the `localStorage` effect; default role `viewer` until loaded. Verify against `node_modules/next/dist/docs/` first. *(§3.5)*
- [ ] **B10** Wall hardening: fixed slots, per-tile visibility pausing + live-tile cap, stream health (fps, frame age), shared clock, stream-timestamp source. *(P0-2, §3.2)*
- [ ] **B11** Split the 8 files over 1,000 lines into feature folders (`features/alerts`, `features/forensic`, `features/identity`, `features/wall`, …) with data hooks separated from presentational components.
- [ ] **B12** Charts: tokenised colours, `ResponsiveContainer`, no animation on live series, stable axes, real heatmap, empty states, range presets in IST.

### Phase C — Polish
- [ ] **C1** Density modes (`comfortable | compact | wall`) and a Settings toggle; ≥2560px scale-up.
- [ ] **C2** Single command bar header (replace two-row chrome); move Export/Settings to a menu; remove the `118px` constant.
- [ ] **C3** Replace emoji with Lucide icons everywhere; rewrite jargon labels.
- [ ] **C4** Keyboard map + `?` overlay; roving tabindex for the camera grid; skip link; `<h1>` per view; landmarks.
- [ ] **C5** Skeleton screens for every query-backed panel; optimistic updates for ack, dismiss, camera toggle, rename.
- [ ] **C6** Evidence player: real `<video controls>` fallback, frame-accurate stepping tied to fps, bbox/keypoint overlay on the clip, download/export with chain-of-custody hash, keyboard shortcuts implemented.
- [ ] **C7** Performance pass: `React.memo` list rows, virtualise ledgers, `select` in queries, remove `backdrop-blur`, serve crops by URL (enable Next image optimisation where sensible).
- [ ] **C8** Test net: a Playwright suite with seeded fixtures (no `E2E_PASSWORD` skip), axe checks on each workspace, visual snapshots at 1440, 1920, 2560, 3840 wide, and a mocked-WebSocket test for disconnect/reconnect/stale states.

---

## 7. What is already good (keep)

- OKLCH neutral token set, dark-first `color-scheme`, and semantic `success/warning/info/destructive` tokens exist in `globals.css` — they just need to be used.
- Zod schemas + adapters at the API boundary (`lib/schemas.ts`, `lib/api/adapters.ts`); `typescript.ignoreBuildErrors:false`.
- WebSocket client has exponential backoff (1 s × 1.5, capped at 10 s, no jitter), `online` listener and clean disposal.
- Display timezone is centralised in `lib/format.ts` (IST) with robust naive-timestamp parsing; the *forensic form* is the outlier.
- Role gating (`canEdit`/`canAdmin`) with explanatory `title`s; login form has proper labels and `autoComplete`.
- `handlePurgeNoise` (dry-run → count → confirm) is the right destructive-action pattern to generalise.
- Per-tab boundaries and `tabular-nums`/mono on header KPIs are a sound start.
- Evidence-player concept (clip + keypoint snapshot + speed + frame-step) is strong; it needs error handling and accessibility.

---

## 8. Open questions for the team

1. Does the backend return face crops/bboxes for forensic matches today, or only the fields in `ForensicMatch`? (Decides whether B7 needs a contract change first.)
2. Is a soft-merge/undo endpoint feasible? If not, the merge dialog must lean on type-to-confirm and an exported pre-merge snapshot.
3. How many cameras and how many concurrent MJPEG streams does a typical wall run, and are sub-streams available?
4. Is audio alerting acceptable in the control room, and who owns severity policy (critical vs high)?
5. Will operators run multiple monitors/windows? (Raises the priority of B9.)
6. Which server value defines similarity bands, so the UI never hard-codes `0.80/0.72/85/60`?
