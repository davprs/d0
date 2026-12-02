# Design system — THROWAWAY PROTOTYPE

This example explores the contract between a design owner and a coding agent. Its example values are placeholders, not a proposed brand.

## Sources of truth

- `tokens.css` owns every design value. Do not duplicate hexadecimal colors, pixel radii, font sizes, or spacing values here.
- This file owns meaning: when and why to use tokens and Spartan NG components.
- Spartan NG owns component behavior and accessibility primitives.
- The agent must not introduce a one-off value or change this contract without the design owner's explicit approval.

## Principles

1. Use semantic roles such as `primary` and `surface-muted`, not raw color names, in application code.
2. Prefer an existing Spartan NG component over custom markup with equivalent behavior.
3. Keep the same tokens and component guidance in SSR and static builds. Design application requires no runtime JavaScript.
4. Preserve visible focus, readable contrast, and usable loading, empty, error, and disabled states.

## Color roles

| Semantic token | Use it for | Do not use it for |
| --- | --- | --- |
| `--d0-color-background` | Page canvas | Cards or raised surfaces |
| `--d0-color-surface` | Cards, dialogs, and panels | Page background |
| `--d0-color-surface-muted` | Secondary regions and subtle grouping | Disabled text |
| `--d0-color-text` | Primary readable content | Decorative accents |
| `--d0-color-text-muted` | Secondary text that still meets contrast requirements | Placeholder-only instructions |
| `--d0-color-primary` | Primary actions and active emphasis | Large page backgrounds |
| `--d0-color-secondary` | Secondary emphasis and supporting actions | Competing primary actions |
| `--d0-color-tertiary` | Tertiary accents and illustrative highlights | Text without a contrast check |
| `--d0-color-border` | Default separators and control boundaries | Focus indicators |
| `--d0-color-focus` | Keyboard focus indication | Decorative borders |
| `--d0-color-danger` | Destructive actions and errors | Routine warnings |

Every foreground/background pairing must be checked for contrast. Status meaning must not rely on color alone.

## Typography

Use `--d0-font-body` for ordinary content and `--d0-font-heading` for headings. Use the named size roles `body-sm`, `body-md`, `body-lg`, `heading-sm`, `heading-md`, and `heading-lg`; do not introduce arbitrary font sizes. Keep body copy at `body-md` by default and preserve the documented line-height pairing.

## Spacing and shape

Use `--d0-space-1` through `--d0-space-8` for layout and component gaps. Use `--d0-radius-sm` for compact controls, `--d0-radius-md` for inputs and cards, and `--d0-radius-lg` for prominent containers. `--d0-radius-full` is reserved for pills and circular controls. Do not use border radius to communicate status.

## Spartan NG component guidance

### Button

Use a button for an action, never for navigation. Use the primary variant for the single most important action in a region, secondary for supporting actions, ghost for low-emphasis actions, and danger only for destructive actions. Always provide a text label or accessible name and explicit loading/disabled behavior.

### Input

Use a visible label; placeholder text is supplemental. Associate help and error text programmatically. Do not place essential instructions only inside the input.

### Card

Use a card to group related content and actions, not as the default wrapper for every region. Avoid nested cards. Keep the whole card non-clickable unless it exposes one clear accessible target.

### Alert

Use alerts for timely feedback that needs attention. Pair status color with an icon or text and choose the appropriate live-region behavior.

## Page states

Every page must have explicit loading, empty, error, and success states where applicable. Preserve layout stability during SSR and hydration. Do not hide server-rendering failures behind an indefinite spinner.

## Agent consumption

Before building or changing a page, the agent must:

1. Read this file and inspect the available Spartan NG components.
2. Select components according to their guidance and use only semantic tokens in application code.
3. Keep all values in `tokens.css`; never copy a raw design value into a component or template.
4. If the contract cannot express a need, stop and ask the design owner instead of silently extending it.
5. With approval, update this guidance and `tokens.css` together, then check SSR and static output, keyboard/focus behavior, contrast, and page states.
