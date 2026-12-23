# ADR-0007: UI library: SmartHR UI

- **Status:** Accepted
- **Date:** 2026-12-22

## Context
The web app needs accessible, Japanese-first business UI components (tables, forms, dialogs) for five screens. Every UI string must exist in `ja` and `en`. The app uses Next.js 16.5.3 and React 19.3.1.

## Options
1. **SmartHR UI** (`smarthr-ui`, MIT). A Japanese HR SaaS component library. Its peer dependencies are React ^19.2, React DOM ^19.2 and react-intl ^7, ^8 or ^10.
2. **freee Vibes.** Its published package supports React ≤ 18, so it cannot be installed next to React 19 without overriding peer dependencies.
3. **Plain accessible components** written by us. No dependency, but we would rebuild tables, dialogs and focus handling ourselves.

## Spike (PLAN.md Task 1 Step 4, time-boxed to 2 h)
- Installed `smarthr-ui@105.3.0` and `react-intl@10.2.2` (exact pins) into the Next.js 16.5.3 App Router app.
- Rendered one `Button` and one `Table` (`Th`, `Td`) inside react-intl's `IntlProvider` (our messages) and SmartHR's own `IntlProvider` and `ThemeProvider`, with `smarthr-ui/smarthr-ui.css` imported.
- Result: `next build` succeeded (Turbopack, Cache Components on); `tsc --noEmit` is clean.
- Findings:
  - SmartHR UI components carry no `"use client"` directive, so they must be rendered from client components. `src/app/providers.tsx` and `src/components/*` are client components.
  - The newest react-intl (13.x) is outside smarthr-ui's peer range, so react-intl is pinned to 10.2.2.

## Decision
Option 1, SmartHR UI. Do not use SmartHR's logo. smarthr-ui ships major versions often, so it stays exactly pinned and upgrades are deliberate.

## Consequences
- Locale handling needs two providers: react-intl for our strings, and SmartHR's for its built-in strings.
- Accessibility still has to be verified per screen (axe and the freee guidelines, Task 18). A component library does not guarantee it.

## What would change our mind
- A SmartHR UI major version that drops React 19 support or blocks a Next.js upgrade.
- Vibes publishing a React 19 compatible release.
