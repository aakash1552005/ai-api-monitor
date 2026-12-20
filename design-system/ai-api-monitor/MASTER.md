# AI API Monitor Design System Master (`MASTER.md`)

Generated and adapted using `ui-ux-pro-max`, `design-style-clean`, and `testing-accessibility-auditor`, hardened for strict `Content-Security-Policy: default-src 'self'` (zero external font/CSS/script CDNs).

## Core Visual Direction

- **Style:** Minimalism & Swiss Operational Console (Linear-inspired, non-AI-generated)
- **Layout Mode:** Centered single-column flow on mobile (Parts 1-7 top to bottom); dense 3-card / 4-KPI grid on desktop (`max-width: 1120px`)
- **Theme Support:** Automatic `prefers-color-scheme: light` and `prefers-color-scheme: dark` (respecting user OS theme without flicker)
- **Typography:** System UI stack (`ui-sans-serif, -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif`) and system monospace (`ui-monospace, SFMono-Regular, Consolas, monospace`)
- **Numbers:** Strictly `font-variant-numeric: tabular-nums` on every latency, ratio, date, and counter value

## Verified Semantic Color Tokens (`>= 4.5:1` Contrast)

### Dark Theme (`prefers-color-scheme: dark`)
| Token | Value | Purpose |
| :--- | :--- | :--- |
| `--bg` | `#0B0F17` | Page background |
| `--surface` | `#121824` | Card & table background |
| `--surface-subtle` | `#192132` | Hover & expanded row detail background |
| `--border` | `#273247` | Hairline 1px borders |
| `--text` | `#F8FAFC` | Primary text (> 14:1 contrast) |
| `--text-muted` | `#94A3B8` | Secondary labels (>= 5.4:1 contrast) |
| `--accent` | `#3B82F6` | Single restrained accent (links, active tab, focus ring) |

### Light Theme (`prefers-color-scheme: light`)
| Token | Value | Purpose |
| :--- | :--- | :--- |
| `--bg` | `#F8FAFC` | Page background |
| `--surface` | `#FFFFFF` | Card & table background |
| `--surface-subtle` | `#F1F5F9` | Hover & expanded row detail background |
| `--border` | `#E2E8F0` | Hairline 1px borders |
| `--text` | `#0F172A` | Primary text (> 15:1 contrast) |
| `--text-muted` | `#475569` | Secondary labels (> 7.0:1 contrast) |
| `--accent` | `#2563EB` | Single restrained accent (links, active tab, focus ring) |

### Status-Only Semantic Colors (Paired With Visible Status Text Always)
| Status | Dark Text / Light Text | Usage |
| :--- | :--- | :--- |
| `OK` (`green`) | `#22C55E` / `#15803D` | Valid JSON + valid probe (`counts_in_24h_denominator = true`) |
| `Rate-limited` (`amber`) | `#F59E0B` / `#B45309` | HTTP `429` (`counts_in_24h_denominator = true`) |
| `Model retired` (`grey`) | `#94A3B8` / `#475569` | HTTP `404` (`counts_in_24h_denominator = false`) |
| `Failing` (`red`) | `#EF4444` / `#B91C1C` | `TIMEOUT`, `PROVIDER_5XX`, `NETWORK_ERR`, `SCHEMA_INVALID` |

## Non-Negotiable UI & Accessibility Rules

1. **Parts 1-3 Above First Mobile Fold:** Header + Live pill + 3 Provider cards + 4 Headline counters fit compactly without wasted hero banners.
2. **Color-Blind & Screen-Reader Safe:** Status pills, 24h strip tooltips, and Chart.js legends always pair color with explicit text labels (`OK`, `Rate-limited`, `Model retired`, `Failing`) and ARIA labels. No emoji icons; use inline `<svg>` with `aria-hidden="true"`.
3. **Interactive Targets & Keyboard Nav:** Every tab, expandable probe row, accordion toggle, and timeframe button has `min-height: 44px`, `cursor: pointer`, clear `:focus-visible` outlines, and `aria-expanded` / `aria-pressed` states.
4. **Reduced Motion:** Only animation is the subtle pulse on the `Live` green dot, disabled cleanly under `@media (prefers-reduced-motion: reduce)`.
5. **Security & CSP Hygiene:** Zero `innerHTML` with API strings (`textContent` only), zero inline `<script>` tags, zero `style="..."` attributes, vendored `vendor/chart.umd.min.js`.
