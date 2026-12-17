# Sentinel design brief

**Audience.** (1) A retail F&O / crypto-perps trader in India running a TradingView bot on Delta, often on a phone, often reading English as a second language. (2) A Delta product manager judging whether this could ship inside the Trading Bot. (3) Hackathon judges who will take the keyboard.

**Tone.** Calm, exact, accountable. A risk tool should feel like a well-kept ledger or a flight checklist, not a casino and not a generic "AI dashboard". No gradients, no glow, no neon. Numbers are the hero; colour is reserved for verdicts.

**Principles borrowed (not copied) from real products.**
- *Stripe Radar's* rule/score receipts: every automated decision shows the rule that fired and the number that tripped it.
- *Zerodha Kite / Nudge*: risk warnings inline at the point of order, in plain language, with Hindi support; no modal walls.
- *Aviation checklists / Apple Health "nutrition-label" cards*: scannable rows, one status glyph per row, left-aligned labels, right-aligned tabular numbers.

**Tokens.**
- Type: IBM Plex Sans (UI), IBM Plex Mono (all numbers, ids, codes, tabular), IBM Plex Sans Devanagari (Hindi). Scale 12 / 13 / 15 / 18 / 24 / 32 / 48 (1.25 ratio, 48 reserved for the verdict badge and grade letter).
- Colour (light / dark): paper `#F5F3EE` / ink `#0F1316`; surface `#FFFFFF` / `#161B20`; line `#E2DED5` / `#262D34`; text `#14181C` / `#E6E8EA`; muted `#5E646B` / `#98A0A8`.
  Verdicts (AA on both themes, always paired with an icon + word): ALLOW `#17804D`, RESIZE `#A86400`, BLOCK `#BE2F26`, HEDGE `#2C64B8`. Brand mark: ink + a single 2px "guard line".
- Spacing 4-pt grid (4, 8, 12, 16, 24, 32, 48). Radius 6 (controls) / 10 (cards). Elevation: borders, not shadows; one 1px shadow on the floating verdict only.
- Motion: 120 ms ease-out for state changes; verdict badge "settles" (opacity + 4px translate); all motion disabled under `prefers-reduced-motion`.

**Components.** Top bar (environment pill TESTNET + LIVE DATA, data-freshness stamp, kill switch, theme, language); market strip; sticky journey stepper (7 steps); Health-Contract label (grade letter, stats, drift meter, 3×3 regime heat map with "you are here"); alert form with segmented controls; Trust Ladder segmented control; judge controls (volatility slider, scenario chips, chaos button); verdict badge (original → approved); seven-check list; receipt with language toggle and "model-written / rule-based" provenance tag; Ask Sentinel; order panel with explicit error-to-action mapping; VaR gauge; cohort sliders + survival chart; replay equity chart + "Saved you" counter; Risk Radar; activity log table; skeleton, empty, error, offline and stale states; risk disclaimer footer.

**Information hierarchy for a decision.** Verdict first (large badge, size before → after), then the one-line reason, then the seven checks with numbers, then the narrative and follow-up questions. Advanced numbers live behind disclosure.

**Accessibility.** WCAG AA contrast; never colour alone (glyph ✓ ! ✕ ◆ + word); visible focus rings; all controls keyboard-reachable; `aria-live` on the verdict; glossary terms are focusable with plain-language tooltips; responsive from 360 px to wide desktop.

**Logo.** A shield drawn as an "S": top bar, upper-left side, a middle bar (the "guard line"), lower-right side, and a chevron point, with a short lower-left terminal. It uses a single stroke with round joins. Ink on paper (`#14181C` on `#F5F3EE`) or light on ink (`#E6E8EA` on `#0F1316`). Optional guard line in ALLOW green `#17804D`, used in the app header only. The wordmark is IBM Plex Sans SemiBold. Files: `app/static/brand/` (mark, mark-guard, mark-light) and `app/static/favicon.svg` (adapts to light/dark, stroke thickened for 16 px).

## v2 visual layer (17 Dec 2026)
References: *Matrices — graphs* (Fabian Barszcz for tonik, Dribbble) for the data-tool shell, and Apple **Stocks** for the market view. No new controls were added and every number shown is live.
- **Shell:** a near-black sidebar holds the logo, a **watchlist** (BTCUSD / ETHUSD rows with live price, 24h change pill and a 24h sparkline, Stocks-style), the grouped journey nav (Trade · Guard · Insights) and the kill switch pinned at the bottom. The white workspace has a 52 px top bar (breadcrumb, environment, freshness, language, theme).
- **Quote header:** symbol and name, a large mono price, a green/red change pill, regime and funding, and a 7-day hourly area chart whose gradient is green or red with the 7-day direction.
- **Panels:** flat, 1 px hairlines, 12 px radius, no shadows except the order ticket. Light-grey filled inputs with an accent focus ring. Track-style segmented controls. **Underline tabs** for views (Value) and the USP bar.
- **Charts:** dark tooltip with square markers, solid square legend at bottom-left, soft gradient fills. "With vs without Sentinel" charts shade the **gap between the lines** (green where Sentinel is ahead, red where behind), so the band itself is the effect.
- **Tables:** dense data grid, 11.5 px grey headers, hover rows, journal summary as a single grey summary row (Matrices "Count / Sum" style).
- **Accent:** violet `#5B57D9` (dark `#8E8AF5`) only for navigation and active states; verdict colours unchanged.

## v3: iOS Stocks, dark-first (17 Dec 2026)
Reference: *iOS Stocks Redesign* (Dylan Chasse, Dribbble). Dark is now the default theme; the theme button switches to light.
- **Apple system palette:** black canvas, `#1C1C1E` sheets, `#2C2C2E` fills, 0.5 px `#38383A` separators, grey `#8E8E93` secondary labels. Green `#30D158`, red `#FF453A`, orange `#FF9F0A` and blue `#0A84FF` are the only colours, each carrying meaning. Light mode uses the iOS light equivalents.
- **Type:** SF on Apple devices, Inter elsewhere. Numbers use tabular figures instead of monospace. IBM Plex Mono is kept only for ids and reason codes; the wordmark stays IBM Plex Sans. Large titles are 22 px bold, with 34 px for the quote symbol and 36 px for the price.
- **Calmer by subtraction:** no card borders or section numbers; sheets instead of boxes; tables and checks as hairline iOS lists; the USP bar is one quiet line; each check's rule and code move to a hover tooltip (still in Audit details); passing checks show a muted "ok".
- **Controls:** iOS segmented control (translucent track, raised selected segment), filled rounded inputs, 12 px-radius buttons, the system-blue accent, and a red kill-switch label.
- **Charts:** a 2 px line with a gradient fading to black, dotted hairline grid, one axis label per day, and an iOS tooltip (`#2C2C2E`, 10 px radius).

## v6: blocks + landing (17 Dec 2026)
- **Blocky system:** no rounded cards. Sections are sharp rectangles stacked with shared 1 px seams, and inner groups (ticket and account, checks and receipt, label and heat map, KPI rows, stats, journal summary) tile inside them with the same seams, so every rectangle fits flush against its neighbours. Controls have 2 px corners.
- **Landing:** a live mosaic of real Delta prices fills the screen behind a gradient veil. The shield mark draws itself, "checked" gets a drawn underline, counters count up from live endpoints, and four feature blocks link into the app. Reduced motion shows everything static.

## v5: views, live candles, Beta (17 Dec 2026)
- The top bar now **switches views** instead of scrolling one long page: Markets (live chart and overview), Trade, Guard (alert → receipt → order), Contract, Protect, Value, Activity, Beta.
- **Markets:** candlesticks by default, plus line and bars; a green "Live" indicator while the WebSocket streams; a 24h stats strip; top gainers and losers.
- **Beta:** the Live Risk Scanner table (summary row, search, tier filter, sortable columns, leverage bars, tier pills, method disclosure).
- Fluid width up to 1680 px; the side margins shrink as the screen grows (176 px each side at 1920).

## v4: ground-up redesign (17 Dec 2026)
The three stacked style layers were replaced by **one** stylesheet: one token set (apple.com dark and light palettes), one type scale (SF / Inter, tabular numbers), one 8-pt spacing scale and one component vocabulary.
- **Top navigation** replaces the sidebar: a 52 px translucent bar with the logo, centred section links (Trade · Contract · Alert · Receipt · Order · Protect · Value · Activity), language, theme and kill switch.
- **Live ticker** under the nav: all 250 Delta India perpetuals (`GET /api/v1/tickers`, real marks and 24h change, refreshed every 5 s, sorted by 24h volume). Each price flashes green or red on change; the ticker pauses on hover and becomes a plain scroll under reduced motion.
- **Hero:** a 64 px live price that tweens and flashes on every tick (5 s), the change and regime/funding, two instrument tiles (live price, 24h sparkline, change pill), and a full-width 7-day chart.
- **Less on screen:** each section leads with its key numbers. Strategy Bench, self-calibration, secondary value metrics, audit details and webhook setup sit behind native disclosures. The ticket preview shows one reason and one fix; the desk journal shows the latest five trades (the full history is in Activity).
- **No uneven space:** a centred 1200 px column with 32 px gutters, balanced two-column grids (the check list is a raised panel stretched to the receipt column's height), and a sticky order ticket.
- **Motion, all driven by real data:** price tween and flash, ticker glide, KPI count-up, section fade-in on scroll, chart draw-in. All of it is disabled under `prefers-reduced-motion`.
