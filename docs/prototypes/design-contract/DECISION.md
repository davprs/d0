# Accepted design-guidance contract

- `design.md` is optional user-owned guidance interpreted only by the agent. It is not generated or semantically validated by d0.
- Without guidance, the built-in appearance lives in code-owned CSS variables and component definitions. The agent preserves it and asks before changing it.
- Supplied guidance authorizes the agent to change tokens, component patterns, and page styling without further approval unless ambiguous or conflicting.
- Exactly one of `ui.spartan`, `ui.zorro`, or `ui.primeng` is selected. Spartan is the default; unselected libraries are absent.
- Spartan uses Tailwind CSS. NG-ZORRO and PrimeNG use native theming, with Tailwind only when independently selected.
- Optional theming provides system/light/dark modes, a persistent selector, and flash-free CSP-compatible SSR/static initialization.
- Optional localization provides UI-message translations, default/fallback languages, and a language selector in SSR and static builds. Localized URLs/SEO and user-content translation remain application decisions.
- Concrete values stay centralized in code-owned variables and application components use semantic roles.
- The agent verifies components, themes, localization, CSP, accessibility, hydration, and page states in both rendering modes.
