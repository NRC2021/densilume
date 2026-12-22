# Signature look board — token values and contrast table

Issue #253 (R0-2). The board itself is
[`signature-look-board.svg`](signature-look-board.svg). River approved these
values on 2026-12-21 ([#253](https://github.com/NRC2021/densilume/issues/253#issuecomment-7935386398)); the final token format lands with the
theme engine in #256.

## Look

The signature retro-scanner look is **Film Gate** (formerly proposed
as "Lamphouse", dropped after a collision check on 2026-12-16): warm black and
charcoal surfaces, cream text, amber accent, glowing LED status lights and
bevelled sections, in the spirit of old scanner software brought into the 2020s.

## Tokens

### Surfaces and text

| Token | Value | Use |
|---|---|---|
| `background` | `#1E1B18` | Window frame |
| `surface` | `#2A2622` | Panels, tools, header |
| `surface-raised` | `#35302A` | Cards, hovered rows |
| `bevel-light` | `#4A4239` | Top/left bevel edge |
| `bevel-dark` | `#15120F` | Bottom/right bevel edge |
| `text` | `#F2E9DC` | Primary text |
| `text-muted` | `#B8AC9C` | Secondary text |
| `control-border` | `#8A7F70` | Borders of inputs, buttons and cards (≥ 3:1 on surface) |
| `link` | `#8CC8FF` | Links |
| `link-visited` | `#C79BFF` | Visited links |
| `accent` | `#E0A458` | Primary buttons, active tab |
| `focus` | `#7FD1E8` | Focus ring (2–3 px outside the control) |

### Status (always paired with text, never colour alone)

| Token | Value | Use |
|---|---|---|
| `status-ok` | `#6FCF97` | Ready / done |
| `status-warn` | `#F2C94C` | Busy / warning |
| `status-error` | `#F07171` | Failure |
| `status-idle` | `#B8AC9C` | Idle, flat LED |
| `led-style` | `glow` | Glow while active; flat when idle |

### Canvas and plots

| Token | Value | Use |
|---|---|---|
| `canvas-surround` | `#3C3C3C` | Neutral grey area around the picture — no texture, no animation |
| `plot-red` | `#E05A5A` | Red histogram/curve |
| `plot-green` | `#5AD07A` | Green histogram/curve |
| `plot-blue` | `#5A8FE0` | Blue histogram/curve |

### Shape, motion and fonts

| Group | Values |
|---|---|
| Shape | radius `8`, border width `1.2`, `bevel` on, `gloss` `0.25`, `elevation` `1`, `texture-chrome` none |
| Motion | fast `120 ms`, normal `200 ms`, easing `ease-out`, `led-pulse` `1.2 s`; LEDs pulse only while busy, no animation at idle, every duration `0` when the desktop turns animations off |
| Fonts | UI family system sans, heading family sans, readout family monospace, font scale `1.0`, heading weight `700`; font family names only, never font files |

## Contrast table (WCAG)

Text rules: at least **4.5:1**. Focus rings, borders and status colours: at
least **3:1**. The neutral-surround rule is per the token rules in ADR-0012
(#252).

| Pair | Colours | Ratio | Rule | Result |
|---|---|---|---|---|
| text on background | `#F2E9DC` on `#1E1B18` | 14.25:1 | ≥ 4.5 | pass |
| text on surface | `#F2E9DC` on `#2A2622` | 12.49:1 | ≥ 4.5 | pass |
| text on surface-raised | `#F2E9DC` on `#35302A` | 10.86:1 | ≥ 4.5 | pass |
| text-muted on surface | `#B8AC9C` on `#2A2622` | 6.73:1 | ≥ 4.5 | pass |
| accent on background | `#E0A458` on `#1E1B18` | 7.85:1 | ≥ 4.5 | pass |
| accent on surface | `#E0A458` on `#2A2622` | 6.88:1 | ≥ 4.5 | pass |
| focus on surface | `#7FD1E8` on `#2A2622` | 8.71:1 | ≥ 3 | pass |
| control border on surface | `#8A7F70` on `#2A2622` | 3.82:1 | ≥ 3 | pass |
| status-ok on surface | `#6FCF97` on `#2A2622` | 7.90:1 | ≥ 3 | pass |
| status-warn on surface | `#F2C94C` on `#2A2622` | 9.46:1 | ≥ 3 | pass |
| status-error on surface | `#F07171` on `#2A2622` | 5.22:1 | ≥ 3 | pass |
| link on surface | `#8CC8FF` on `#2A2622` | 8.45:1 | ≥ 4.5 | pass |
| link-visited on surface | `#C79BFF` on `#2A2622` | 6.84:1 | ≥ 4.5 | pass |
| plot-red on canvas surround | `#E05A5A` on `#3C3C3C` | 3.04:1 | ≥ 3 | pass |
| plot-green on canvas surround | `#5AD07A` on `#3C3C3C` | 5.64:1 | ≥ 3 | pass |
| plot-blue on canvas surround | `#5A8FE0` on `#3C3C3C` | 3.38:1 | ≥ 3 | pass |

Rules checked:

- **Neutral canvas surround:** `#3C3C3C` is neutral grey; no gradient, texture or
  animation behind or over the picture (T3).
- **Plot hues:** red, green and blue stay near their true hues.
- **Status not by colour alone:** every LED carries its state in text (and in
  its accessible name).
- **Text contrast:** every text pair is ≥ 4.5:1; focus, borders and status
  colours are ≥ 3:1.
