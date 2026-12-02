# Example user design guidance — THROWAWAY PROTOTYPE

This is an example of an optional file supplied by a design owner. d0 does not generate or semantically validate it. If it is absent, the generated project's built-in appearance lives in code-owned CSS variables and component definitions, and the agent asks before changing that appearance.

If this file is present, the agent may change tokens, component patterns, and page styling without further approval unless these instructions are ambiguous or conflicting.

## Sources and responsibilities

- Code-owned token stylesheets contain concrete default values. Application components use semantic roles rather than scattered literals.
- This optional file communicates the design owner's intent to the agent; it is not CLI or generator configuration.
- Exactly one Angular component library is selected: Spartan NG by default, NG-ZORRO, or PrimeNG. The other libraries are absent.
- Spartan uses Tailwind CSS. NG-ZORRO and PrimeNG use native theming, with Tailwind added only when independently selected.

## Principles

1. Use semantic roles such as `primary` and `surface-muted`, not raw palette names, in application code.
2. Prefer the selected library's components over custom markup with equivalent behavior.
3. Keep design behavior compatible with SSR and static output.
4. Preserve visible focus, readable contrast, localization, and usable loading, empty, error, and disabled states.

## Color roles

| Semantic token | Use it for | Do not use it for |
| --- | --- | --- |
| `--d0-color-background` | Page canvas | Cards or raised surfaces |
| `--d0-color-surface` | Cards, dialogs, and panels | Page background |
| `--d0-color-surface-muted` | Secondary regions and subtle grouping | Disabled text |
| `--d0-color-text` | Primary readable content | Decorative accents |
| `--d0-color-text-muted` | Secondary readable text | Placeholder-only instructions |
| `--d0-color-primary` | Primary actions and active emphasis | Large page backgrounds |
| `--d0-color-secondary` | Supporting actions and emphasis | Competing primary actions |
| `--d0-color-tertiary` | Tertiary accents and highlights | Text without a contrast check |
| `--d0-color-border` | Separators and control boundaries | Focus indicators |
| `--d0-color-focus` | Keyboard focus indication | Decorative borders |
| `--d0-color-danger` | Destructive actions and errors | Routine warnings |

Check foreground/background contrast in every enabled theme. Never communicate status through color alone.

## Typography, spacing, and shape

Use the code-owned font, text-size, spacing, and radius roles. Keep body copy at the default body size with its documented line-height. Use small radius for compact controls, medium for inputs/cards, large for prominent containers, and full only for pills/circular controls. Do not add one-off literals to component templates.

## Component and page guidance

Use the selected library's accessible components and document its variants in application-specific guidance. Buttons perform actions rather than navigation; primary emphasis is reserved for the most important action in a region. Inputs have visible labels and associated help/error text. Cards group related content without nesting. Alerts pair status color with text or an icon.

Every page has explicit loading, empty, error, and success states where applicable. Preserve layout stability during SSR and hydration. Keep user-visible strings in the localization message model when localization is selected.

## Optional themes and localization

When theming is selected, support system, light, and dark modes with a persistent selector and flash-free, CSP-compatible initialization in SSR and static builds. When localization is selected, provide UI-message translation, default/fallback languages, and a language selector in both rendering modes. Localized URLs/SEO and translation of user-authored content are application decisions, not implied by this file.

## Agent behavior

1. Read this file when present and inspect the selected component library and code-owned tokens.
2. Apply the guidance without asking for additional design approval unless it is ambiguous or conflicting.
3. Without this file, preserve the default appearance and ask before changing it.
4. Keep concrete values centralized and use semantic roles in application code.
5. Verify the selected library, every enabled theme and locale, CSP behavior, keyboard/focus behavior, contrast, hydration, and page states in SSR and static builds.
