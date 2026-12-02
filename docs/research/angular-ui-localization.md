# Research: Angular UI variants, theme bootstrap, and localization

- **Ticket:** [davprs/d0#22](https://github.com/davprs/d0/issues/22)
- **Parent:** [davprs/d0#1](https://github.com/davprs/d0/issues/1)
- **Research date:** 2026-12-02
- **Scope:** integration and security facts for the three mutually exclusive UI variants, optional theme and localization features, SSR and static output. This report does not select product policy and does not implement d0.
- **Method:** current first-party documentation, package metadata, and web specifications. No prototype was built; items requiring empirical confirmation are marked as open decisions.

## Executive findings

1. **The current documentation baseline is Angular 22.** Angular's live docs identify themselves as v22.3.2. Current package metadata is Spartan Brain 1.11.2 (Angular `>=21 <23`, Tailwind `>=4`), NG-ZORRO 22.2.1 (Angular `^22.0.0`), and PrimeNG 22.1.6 (Angular and CDK `^22.1.0`). These ranges, rather than the library major number alone, should drive generator compatibility checks.[S1] [S2] [S3] [S4] [S5]
2. **The three variants have materially different theme adapters.** Spartan requires Tailwind v4 and copies editable Helm source; NG-ZORRO's stable theme path is compiled CSS/Less and its CSS-variable dynamic theme remains explicitly experimental; PrimeNG styled mode uses primitive/semantic/component design tokens and generates styles at runtime. A common application-facing semantic-token layer is feasible, but a single library-token file is not.[S6] [S7] [S24] [S34] [S9] [S10]
3. **Tailwind pruning and variant pruning are different problems.** Tailwind scans source text to emit used utilities; it does not remove an unselected component library from `package.json`, the lockfile, source, global styles, or deployment artifacts. Only-selected-library guarantees need generator and repository/artifact checks in addition to bundler tree shaking.[S11]
4. **Flash-free theming must run before Angular and outside its hydrated DOM subtree.** The bootstrap should separate the stored preference (`system`, `light`, or `dark`) from the effective scheme (`light` or `dark`), validate persisted input, and apply the shared selector to `document.documentElement`. Browser-only storage and media APIs cannot run during SSR/prerendering. Angular warns against server/client conditional content and DOM changes inside the hydrated tree.[S12] [S13]
5. **Strict script CSP and strict style CSP must be analyzed separately.** A same-origin external bootstrap avoids inline-script CSP in both rendering modes. SSR can instead use a fresh per-response nonce; an unchanged static host cannot safely hard-code one. Angular `security.autoCsp` can hash inline scripts for static output, but it covers scripts only, cannot be used with SSR, and interacts with any CSP header. Without per-response nonces, Angular's documented static style fallback is `style-src 'self' 'unsafe-inline'`; PrimeNG also exposes a nonce for dynamically generated style elements.[S14] [S10]
6. **Angular's built-in i18n is build-time, one complete application variant per locale.** It provides AOT-compiled localized variants, locale-aware Angular pipes, configurable missing-translation diagnostics, and locale-specific `lang`/base href output. A selector normally navigates to another locale URL rather than mutating translations in a running app. SSR can negotiate `Accept-Language`; static output cannot and shifts that responsibility to the host.[S15] [S16] [S17]
7. **Runtime libraries trade locale variants for runtime loading and synchronization work.** ngx-translate v18 and Transloco can switch UI messages in place, but translations must be loaded before rendering to avoid flicker, server and client must initially select the same language, and Angular locale data plus library-owned messages must be synchronized separately. Current Transloco documentation targets v9 alpha/`@next`, so it is especially version-sensitive.[S18] [S19] [S20] [S21]
8. **“Fallback language” has three distinct meanings:** initial locale negotiation, a missing-message fallback, and behavior when a translation file fails to load. The selected engine does not by itself settle all three, and an explicit user choice, URL, cookie/storage, `Accept-Language`, and default locale need a defined precedence.[S16] [S17] [S20] [S22]

## 1. Accepted context and non-goals

The accepted design contract says exactly one of `ui.spartan`, `ui.zorro`, or `ui.primeng` is present; Spartan is the default; Spartan uses Tailwind; NG-ZORRO and PrimeNG use native theming with Tailwind only when independently selected. Optional theming includes system/light/dark, persistence, and flash-free CSP-compatible SSR/static initialization. Optional localization covers UI messages, default/fallback languages, and a selector in both rendering modes. Localized URLs/SEO and user-content translation remain application decisions.[D0]

Accordingly, this report treats URL-prefixed locale output as a deployment consequence of Angular's built-in i18n, **not** as a new requirement to design localized SEO. It also does not rank component libraries or choose between build-time and runtime translation.

## 2. Version-sensitive baseline

| Item observed on 2026-12-02 | Current fact | Integration consequence |
| --- | --- | --- |
| Angular | Live documentation footer reports **22.3.2**. | Re-check APIs at each generator update; do not carry forward examples from older major versions.[S1] |
| Spartan | Brain **1.11.2**; peers include Angular/CDK `>=21.0.0 <23.0.0`, Tailwind `>=4.0.0`, and `tw-animate-css >=1`. The support page lists Angular 21 and 22 as supported and Angular 20 as unsupported. | Pin and test the Brain/CLI/Helm generation together; generated Helm source can drift independently of the installed Brain package.[S2] [S6] [S23] |
| NG-ZORRO | **22.2.1**; Angular peers `^22.0.0`; project policy keeps its major aligned with Angular. | The Angular 22 variant should not be generated with an older NG-ZORRO major.[S3] [S5] |
| PrimeNG | **22.1.6**; Angular and CDK peers `^22.1.0`. | It has a narrower minimum than the other variants: Angular 22.0 is not enough for this release.[S4] |
| Tailwind | Live docs show **v4.3**; Spartan requires v4. PrimeNG's CSS plugin path supports v4, while its JS plugin path is for v3. | Keep v4-only CSS configuration out of native variants unless Tailwind was independently selected.[S6] [S11] [S25] |
| ngx-translate | **v18** is the supported major and its compatibility table covers Angular 18–22. | Its v18 signal-driven behavior and SSR guidance should not be inferred from v17 examples.[S19] [S26] |
| Transloco | Current quickstart says **v9 is alpha** and installs `@jsverse/transloco@next`. | A production decision needs an explicit stable/alpha version decision and a pinned compatibility test; current docs are not a stable-v8 contract.[S18] |

PrimeNG v22 also changes the standard preset assumption to a 16px root font size. It ships 14px compatibility presets only until June 2027, so copied older theme examples can silently change sizing.[S9]

## 3. Mutually exclusive UI variants

### 3.1 Integration matrix

| Area | Spartan NG | NG-ZORRO | PrimeNG |
| --- | --- | --- | --- |
| Component model | Two layers: npm-installed, unstyled accessible **Brain** primitives and editable, Tailwind-styled **Helm** source copied into the repository. Angular CDK is required for overlays/accessibility. Docs describe SSR compatibility and zoneless readiness.[S6] | Complete Angular component package with individual secondary entry points; `ng add` is the documented setup path.[S3] [S35] | `providePrimeNG` configures the application; component imports are individual so unused components need not be included.[S8] |
| Required styling | **Tailwind v4 is mandatory.** Its preset imports the CDK overlay styles and `tw-animate-css`; app CSS registers semantic variables through `@theme inline`.[S6] | Native prebuilt CSS or Less. Default, dark, compact, and Aliyun theme entries are documented. Tailwind is not a core requirement.[S24] | Native styled mode is design-token based and does not depend on Tailwind. Unstyled mode and an official Tailwind plugin are separate options.[S9] [S25] |
| Theme ownership | Edit copied Helm classes and code-owned CSS variables directly.[S6] [S7] | Override Less variables at build time, select a prebuilt CSS theme, or opt into the experimental CSS-variable path.[S24] [S34] | Extend a preset with `definePreset`; prefer semantic tokens over overriding component classes. Component tokens are for component-specific exceptions.[S9] |
| Dark selector | `.dark` on `<html>` switches the documented variables.[S27] | Predefined dark CSS is a separate stylesheet; the documented runtime approach loads theme bundles and toggles an HTML class. Experimental variable CSS uses `--ant` variables and runtime config.[S24] [S34] | `darkModeSelector` defaults to `system`; a three-way user selector needs a class selector such as `.app-dark` so explicit light can override the OS.[S9] |
| Library-owned UI messages | Helm is application-owned source, so generated visible strings need the same translation audit as other application templates; Brain supplies behavior rather than a documented global message catalog.[S7] | Default internal locale is Chinese. Configure `provideNzI18n`; `NzI18nService.setLocale` supports runtime changes, and a `LOCALE_ID` factory can align built-in Angular localization.[S28] | Global `translation` config and runtime locale updates are documented; community locale packs live in PrimeLocale.[S10] |
| CSP-specific theme concern | Compiled Tailwind/CSS can be external; Angular's own runtime component styles still need a policy.[S14] | Prebuilt theme CSS can be external. Dynamically inserted `<link>` elements need correct load/error handling but are not inline style.[S24] | PrimeNG exposes `csp.nonce` for dynamically generated core `<style>` elements; it must receive the same fresh SSR nonce where that CSP mode is used.[S10] |
| Optional Tailwind coexistence | Intrinsic to the variant. | Independent Tailwind utilities can coexist, but reset/layer order still needs verification. | `tailwindcss-primeui` exposes semantic utilities in styled or unstyled mode. Align PrimeNG and Tailwind dark selectors and put the `primeng` layer before utilities; avoid two competing preflights.[S25] |

### 3.2 Only-selected-library pruning

The accepted “unselected libraries are absent” requirement is stronger than “unused code is usually tree-shaken.” A variant generator should be evaluated at four boundaries:

1. **Manifest/lockfile:** only the selected library and its required peers/transitives are present. Angular CDK may be shared application infrastructure; its presence alone does not imply another UI variant. The Prime Tailwind plugin belongs only when PrimeNG and Tailwind are both selected.
2. **Source:** no imports, generated Helm directories, component wrappers, providers, assets, or translation packs from another variant. Spartan generation should include only requested Helm components; PrimeNG's documented per-component imports should remain selective.[S6] [S8]
3. **Global build inputs:** no other library's theme CSS/Less, Tailwind preset/plugin, icon pack, style preprocessor include, or token adapter in `angular.json`/global CSS.
4. **Built artifact:** inspect JS and CSS for package/theme markers and confirm that lazy routes cannot reintroduce an excluded library. Bundle analysis is a verification aid, not a substitute for the first three checks.

Tailwind v4 emits CSS for utility-like tokens found in scanned source. It ignores `node_modules` by default, supports explicit `@source`, and cannot understand dynamically concatenated class fragments. Therefore copied Spartan Helm classes are naturally visible as repository source, while any third-party source that must be scanned needs explicit registration. Complete class names or static maps are required. This controls utility-CSS size only; it does not prune dependencies or native library CSS.[S11]

## 4. Semantic token mapping

### 4.1 Keep application roles stable

The design contract requires application components to consume semantic roles and concrete values to remain centralized.[D0] A useful adapter boundary is therefore:

```text
application component
  -> code-owned application semantic variable (role, not a color value)
    -> selected-library theme adapter
      -> library token / generated utility / compiled theme
```

Do not expose all three libraries' token names as equally supported application APIs. Their coverage is not one-to-one, and adapter-specific CSS/preset code will be needed for gaps.

| Application role family | Spartan mapping | NG-ZORRO mapping | PrimeNG mapping |
| --- | --- | --- | --- |
| Page/foreground | `--background`, `--foreground` | Application aliases mapped into Less/theme variables or experimental `--ant` variables; exact roles need a token inventory. | Semantic `colorScheme` surface/content tokens in a custom preset. |
| Card/popover/surface | Dedicated card and popover pairs. | Component/theme-specific variables rather than assuming one universal surface token. | Semantic surface tokens; component overrides only for exceptions. |
| Primary and on-primary | `--primary`, `--primary-foreground`. | `@primary-color` and related generated states; experimental runtime `theme.primaryColor` is available on the variable path.[S24] [S34] | Primitive primary palette -> semantic `primary.color` -> component tokens; `--p-primary-color` is the default generated CSS variable example.[S9] |
| Secondary/muted/accent | Dedicated semantic pairs. | Requires explicit mapping to Ant theme roles; do not invent a same-named NG-ZORRO variable. | Semantic tokens and surface/emphasis/highlight groups. |
| Destructive/status | `--destructive`; foreground/status coverage should be checked per generated component. | Ant status/error variables and component states. | Semantic/message/form/component token groups as applicable. |
| Border/input/focus ring | `--border`, `--input`, `--ring`. | Border and component state variables. | Semantic `form.field` and `focusRing` groups.[S9] |
| Radius/typography | `--radius` feeds Tailwind radius utilities; font variables feed `@theme`. | Less variables such as `@border-radius-base`; typography needs its own inventory. | Semantic typography and component tokens; v22 presets assume a 16px root unless using a time-limited compat preset.[S9] |
| Charts/sidebar | Spartan publishes chart and sidebar variable families. | Map only if the application contract actually uses these roles. | Extend the preset only where equivalent application roles are needed. |

Spartan's full variable list and background/foreground pairing are documented, including registration of custom semantic colors with `@theme inline`.[S7] PrimeNG explicitly recommends primitive tokens for palette values, semantic tokens for shared roles, and component tokens for isolated customization.[S9] NG-ZORRO has two different mapping modes: stable compile-time Less/predefined CSS and experimental runtime CSS variables. The latter uses the `--ant` prefix and `NzConfigService`, not PrimeNG-like color-scheme tokens.[S24] [S34]

### 4.2 Token decisions still open

- Which semantic roles are mandatory across every variant, and which are variant-specific extensions?
- Does NG-ZORRO use stable compiled light/dark themes or accept the experimental variable theme as a dependency? The stable runtime-switch example downloads CSS and explicitly warns that project styles can change before the theme stylesheet finishes loading, producing mixed themes.[S24]
- How are contrast pairs, hover/disabled/focus states, charts, and overlays checked rather than merely mapping a base color?
- If Tailwind is independently enabled for a native variant, which layer owns preflight and how are utility overrides ordered?[S25]

## 5. Theme initialization, persistence, CSP, and hydration

### 5.1 State and timing model

Keep two values distinct:

- **Preference:** `system | light | dark`, persisted only after an explicit user choice (if that is the eventual policy).
- **Effective scheme:** `light | dark`, derived from an explicit preference or `matchMedia('(prefers-color-scheme: dark)')` when preference is `system`.

The early bootstrap should be plain browser JavaScript, run before first paint, and apply a validated selector plus `color-scheme` on `<html>`. Using the document element keeps this mutation outside Angular's component root and gives Spartan, PrimeNG, native application CSS, and any NG-ZORRO adapter one shared switch. PrimeNG's `darkModeSelector` must match that switch; its default `system` media behavior alone cannot represent an explicit-light override.[S9] [S27]

`window`, `document`, `navigator`, storage, and media APIs are not generally available during SSR/prerendering. Angular recommends browser-only `afterNextRender` for later browser initialization and warns against rendering different server/client conditional content. Direct DOM manipulation within hydrated components can cause mismatches.[S12] [S13]

Persistence and system-change behavior to verify:

- storage values are parsed with `try/catch`, restricted to the three known preferences, and fall back safely when unavailable or invalid;
- changes to the OS scheme affect the page only while preference is `system`;
- the selector persists only valid values and updates every library adapter atomically;
- if cross-tab synchronization is wanted, it needs an explicit `storage`-event decision;
- first-paint behavior is tested with no choice, each stored choice, invalid storage, light/dark OS settings, blocked storage, and slow script loading.

### 5.2 Strict-CSP initialization choices

| Approach | SSR | Unchanged static HTML | Constraints |
| --- | --- | --- | --- |
| **Same-origin external, parser-blocking bootstrap before paint** | Works with `script-src 'self'`. | Works with `script-src 'self'`; the same file can be cached. | Must complete before paintable app content and have a safe failure/default path. Base-href/locale paths and Nginx asset routing must serve the JS file, not rewrite it to HTML. This avoids inline-script hashes/nonces but does not solve style CSP.[S14] |
| **Inline bootstrap with a fresh nonce** | Supported when the server/edge generates an unpredictable nonce per response and places it in both header and HTML. Angular accepts `ngCspNonce` or `CSP_NONCE`; PrimeNG has its own style nonce setting. | Not safe as a hard-coded value. A static host needs edge transformation to replace a placeholder per response. | Never reuse a nonce across visitors or cache a nonce-bearing SSR response unchanged. Pass the same request nonce to every framework/library consumer that needs it.[S14] [S10] |
| **Inline bootstrap with a content hash** | A manually managed response policy can hash an unchanged script, but Angular `autoCsp` itself is **not available with SSR**. | Angular `security.autoCsp` can hash inline scripts and keep HTML cacheable. | Any bootstrap edit changes the hash. `autoCsp` covers scripts only, emits a meta policy, and requires care because all active policies are enforced; style CSP still needs separate configuration.[S14] |
| **No early script; initialize in Angular** | Technically possible, but stored/system selection arrives after server HTML. | Same limitation. | Does not meet flash-free first paint and can create hydration/text differences. Browser-only work belongs after hydration only for non-first-paint synchronization.[S12] [S13] |

A static Angular application without per-response nonces is not automatically free of inline-style requirements. Angular documents runtime component `<style>` elements and, absent nonces, recommends `style-src 'self' 'unsafe-inline'`; `autoCsp` does not change that. Therefore “strict CSP” must be defined separately for scripts, style elements, style attributes, and dynamically generated third-party styles. A no-`unsafe-inline` style requirement needs a dedicated extraction/runtime proof, particularly for PrimeNG, rather than assuming the early theme bootstrap solves it.[S14] [S10]

### 5.3 Hydration and selector behavior

- Add `provideClientHydration()` to both browser and server bootstrap configurations. Do not treat `ngSkipHydration` as the normal theme fix; Angular describes it as a last resort that destroys/re-renders the affected subtree.[S13]
- Do not conditionally render server-vs-client theme labels or language text. A stored theme can be applied to `<html>` before hydration while the Angular selector's rendered state is reconciled afterward. If SSR must render the actual stored preference immediately, it needs request-visible state such as a validated cookie; localStorage is not visible to the server.[S12] [S13]
- Test theme controls and all component overlays with event replay/hydration enabled. Event replay preserves interactions made before hydration but does not make a wrong initial theme correct.[S13]
- For Angular's built-in i18n blocks, add `withI18nSupport()` when using hydration; otherwise Angular skips hydration and re-renders those components by default.[S13]

## 6. UI-message localization options

### 6.1 Option A: Angular built-in, build-time localization

The Angular CLI extracts marked template/attribute/`$localize` messages into ARB, JSON, XLIFF, or XMB workflows and builds a complete distributable variant for each locale. Template localization requires AOT. The CLI can compile once and then apply translation transformations per locale rather than recompiling the entire app for each one.[S15] [S17] [S29]

**Tradeoffs**

- **Advantages:** translations and Angular `LOCALE_ID` data are part of each variant; Angular date/currency/decimal/percent pipes use that locale; no runtime JSON fetch is needed for template messages; localized prerendered HTML can contain the final text.[S17] [S30]
- **Costs:** every additional locale creates another complete application output and, for static prerendering, another set of pages. Switching language normally means navigation to another variant. Deployment must route each locale and its assets correctly.[S15] [S16] [S17]
- **Missing messages:** the default is a build warning; `i18nMissingTranslation: error` can fail the build. This is the point at which to prevent an incomplete target variant, rather than assuming a runtime fallback chain exists.[S17]
- **SSR:** with `outputMode: server`, Angular documents automatic dynamic redirection from `Accept-Language`.[S16]
- **Static:** each locale is emitted beneath `browser/`, with matching `lang` and base href. Static output performs no `Accept-Language` redirection; the host handles negotiation and not-found behavior.[S16]
- **Hydration:** enable `withI18nSupport()` or accept re-rendering of components with i18n blocks.[S13]

The `--use-at-runtime` option for `ng add @angular/localize` enables runtime use of `$localize` and places the package in runtime dependencies. That API fact should not be conflated with a documented general mechanism for switching all compiled template variants in place.[S31]

### 6.2 Option B: runtime message catalogs

| Concern | ngx-translate v18 | Transloco current docs |
| --- | --- | --- |
| Language switching | `TranslateService` loads JSON through an optional HTTP loader and changes the active language at runtime.[S19] | `setActiveLang`, `load`, `availableLangs`, and `reRenderOnLangChange` support runtime changes.[S20] [S22] |
| First render | Docs recommend app initialization before components render to avoid untranslated flicker.[S19] | Docs recommend preloading the user language and awaiting its translation before app startup to avoid flicker/layout shifts.[S21] |
| Missing-message fallback | `fallbackLang` controls use of fallback text; a `MissingTranslationHandler` is used when no fallback language is set and can be customized.[S20] | `fallbackLang` exists, but `missingHandler.useFallbackTranslation` defaults to **false**, so fallback for missing keys must be deliberately enabled and tested.[S22] |
| SSR/prerender | v18 can render fully translated DOM in one pass when translations are already loaded. Server and client must load the same initial language; bundled JSON or transfer caching can avoid duplicate fetches.[S19] | Preload guidance applies before bootstrap; SSR behavior, transfer caching, and version-specific loaders still need a pinned prototype.[S18] [S21] |
| Version caveat | v18 supports Angular 18–22; only v18 is currently supported.[S26] | Current quickstart and plugin commands use `@next` because v9 is alpha.[S18] |

**Runtime tradeoffs common to both**

- One application build can serve all message languages, and a selector can switch without a full page navigation.
- JSON files introduce request latency, caching, offline/error behavior, and possible untranslated first paint unless loaded before rendering.
- SSR must choose the same initial language on server and client. ngx-translate explicitly notes that reading a language cookie only after hydration causes a visible language flash.[S19]
- Changing a message catalog does **not** by itself change Angular's `LOCALE_ID`, CLDR-backed pipe formatting, `<html lang>`, text direction, NG-ZORRO's internal locale, or PrimeNG's translation config. Those need one synchronized locale coordinator.[S28] [S10] [S30]
- Static hosting is simpler than build-time locale directories: serve the same app and JSON assets. Localized URL design remains outside d0's accepted scope.[D0]

### 6.3 Library message synchronization

- **Spartan:** audit copied Helm source and application-provided labels as part of the application message catalog. Do not assume changing a runtime translation service updates arbitrary hard-coded copied strings.
- **NG-ZORRO:** map the application locale to a supported NG-ZORRO pack and call `provideNzI18n`/`NzI18nService` as appropriate. Built-in Angular variants can use the documented `LOCALE_ID` factory. Note that the package default is Chinese, not English.[S28]
- **PrimeNG:** update its translation configuration at initialization/runtime along with the application messages. PrimeLocale is community-supported, so completeness needs the same fallback review as application catalogs.[S10]

## 7. Fallback and selector semantics

Define these independently:

1. **Initial negotiation:** explicit URL selection, previously saved user choice, request cookie, `Accept-Language`, then default locale. Their precedence is an open product decision. Allowlist supported locale IDs; do not turn a raw header/storage string into a path or locale pack import.
2. **Missing key/message:** use the source/default language, a configurable fallback chain, the key itself, or fail the build/report an error. Angular built-in supports warning/error/ignore build diagnostics; ngx-translate and Transloco have distinct fallback switches and defaults.[S17] [S20] [S22]
3. **Catalog load failure:** retry, retain the previous language, show the default, or present an error. A missing-key fallback does not necessarily solve a failed HTTP load; Transloco separately exposes retry configuration and load-failure events.[S22] [S32]

Selector behavior follows the engine:

- **Built-time variants:** use links or a selector that navigates to the equivalent route in the target locale. Preserve route/query where feasible, persist an explicit choice if required, and let the target variant establish `lang` and locale formatting. This is not an in-place service-only switch.[S16]
- **Runtime catalogs:** load the target catalog before committing the visible language state, then update messages, Angular formatting, component-library locales, `<html lang>`, and direction coherently. Define loading, failure, and rapid repeated selection behavior.
- **SSR:** derive the initial language from request-visible state, not client-only storage after hydration. **Static prerender:** a client-only preference cannot change already emitted HTML without a client update; build-time locale pages avoid that first-paint language swap.[S16] [S19]

## 8. Static builds and Nginx

### 8.1 Built-in localized static output

Angular's current static localization docs establish all of the following:[S16]

- each locale has its own directory, bundles, public assets, `lang`, and base href;
- the source locale can be served at `/` by setting its `subPath` to `""`; otherwise every locale normally has a subdirectory;
- there is no automatic `Accept-Language` handling in static output;
- wildcard routes are not prerendered, so a concrete localized 404 route and host `error_page` mapping are needed for localized not-found pages.

Nginx must therefore:

1. serve existing files directly and use the **current locale's** `index.html` only for application-route fallback, never silently return the default locale for another locale's deep link;
2. preserve each locale's base href and asset paths;
3. adapt Angular's sample `map`/redirect rules if the source locale lives at the root—the supplied example assumes every locale, including the default, has a subdirectory;
4. restrict negotiation to supported locales and define unsupported/missing `Accept-Language` behavior;
5. configure locale-aware not-found handling and test actual 404 status behavior;
6. account for browser/CDN caching of any header-dependent root redirect.

Nginx `try_files` checks files in order and uses the final parameter as an internal redirect; `error_page` can internally redirect to a locale-specific error document.[S33] These mechanisms implement routing only; they do not supply translation fallback or choose selector persistence policy.

### 8.2 Runtime-catalog static output

Use the normal SPA fallback (`try_files ... /index.html`) for application routes, but serve translation JSON, the early theme bootstrap, JS, CSS, fonts, and icons as real files before that fallback. Verify base-href-relative loader URLs; Transloco specifically notes that some deployments need `./assets/...` rather than `/assets/...`.[S18] Cache immutable assets and translation catalogs deliberately so a new app release cannot combine incompatible message keys and catalogs.

### 8.3 SSR behind Nginx

For Angular `outputMode: server`, proxy dynamic application requests to the Angular server rather than applying the static locale-directory recipe. Angular's built-in localized SSR handles `Accept-Language` dynamically.[S16] If using response nonces, ensure the proxy/CDN path does not cache nonce-bearing HTML for reuse and does not strip or contradict the CSP header. Static assets can still be served directly by Nginx.

## 9. Verification matrix for a later implementation

This is a test checklist, not an implementation choice:

- **Variant isolation:** for each variant, inspect manifest, lockfile, source, global styles, and output for the other two libraries; test only the selected component set.
- **Token coverage:** render light/dark states for surfaces, primary actions, destructive/status messages, forms, focus/disabled states, menus/dialogs/tooltips, charts if used, and native controls. Check both contrast and token ownership.
- **First paint:** exercise system/light/dark, all stored states, corrupt/blocked storage, OS changes, reload, deep links, slow network, and both SSR and static HTML. Record that no incorrect-scheme frame appears.
- **CSP:** inventory every inline script/style and runtime insertion; test the actual headers/meta in both modes with CSP violation reporting. Include PrimeNG styles, Angular critical CSS/SRI options, and any CDN transformations.[S13] [S14]
- **Hydration:** no mismatch errors or unexpected subtree re-rendering; verify built-in i18n with `withI18nSupport`, overlays, selectors, and early interactions.
- **Localization:** initial negotiation, explicit selector, missing key, failed catalog, unsupported locale, default locale, plural/select messages, dates/numbers/currency, component-library text, `lang`, and direction.
- **Static hosting:** direct requests to every locale deep link, assets/translation JSON, unknown routes, localized 404s, source-at-root layout if used, and cached repeat visits.
- **Upgrade gate:** rerun peer-range checks and visual/SSR/CSP tests on every Angular or library major/minor bump; regenerate a small Spartan component to detect copied-source drift.

## 10. Open decisions and newly surfaced questions

1. **Compatibility floor:** does d0 track Angular's latest minor, and how are generated lockfiles/pins updated when peers such as PrimeNG require Angular `^22.1.0`?
2. **NG-ZORRO theme path:** is the experimental CSS-variable API acceptable, or must the variant use compiled light/dark bundles with their first-load and atomic-switch complexity?
3. **Semantic coverage:** what exact cross-variant token schema is mandatory, and how are missing roles and component-specific states represented?
4. **Tailwind with native variants:** when independently selected, who owns preflight, cascade layers, dark variants, and semantic utility names?
5. **CSP meaning:** is `style-src 'unsafe-inline'` acceptable on static hosting, or is no-inline style a hard requirement? If the latter, what extraction strategy is proven for Angular and PrimeNG runtime styles?
6. **Bootstrap mechanism:** external parser-blocking script, manually maintained hashes, per-response nonces, or different SSR/static mechanisms? If `autoCsp` is used statically, how are its script policy and the HTTP header kept from blocking each other?
7. **SSR selector state:** should theme/language preferences be cookie-visible for exact server-rendered selector state, or is post-hydration reconciliation acceptable while the early bootstrap only controls the root scheme?
8. **Localization engine:** are multiple build-time locale variants acceptable, or is in-place runtime switching required? Is a third-party runtime dependency acceptable, and would Transloco be considered only after v9 stabilizes?
9. **Fallback policy:** what are the separate default and precedence rules for negotiation, missing messages, and failed catalog loads? Should incomplete build-time catalogs fail CI?
10. **Selection precedence:** how do explicit URL, saved selection, cookie, `Accept-Language`, and default language interact, and what is the canonical route after a selector change?
11. **Locale coordination:** which locales/directions are supported, and how are Angular `LOCALE_ID`, runtime message catalogs, NG-ZORRO/PrimeNG packs, `<html lang>`, and `dir` updated as one operation?
12. **Static layout:** is the source locale at `/` or in its own subdirectory, and how are negotiation redirects cached and localized 404s served?
13. **Copied Spartan source:** what update/audit process reconciles application-translated/customized Helm source with later Spartan CLI generations?

## Sources

All sources were accessed on 2026-12-02. Package registry entries are first-party package metadata; live documentation version numbers are recorded in section 2.

- <a id="s1"></a>**S1:** [Angular v22 documentation (page footer reports v22.3.2)][S1]
- <a id="s2"></a>**S2:** [npm: `@spartan-ng/brain@1.11.2` latest package metadata and peer ranges][S2]
- <a id="s3"></a>**S3:** [npm: `ng-zorro-antd@22.2.1` latest package metadata and peer ranges][S3]
- <a id="s4"></a>**S4:** [npm: `primeng@22.1.6` latest package metadata and peer ranges][S4]
- <a id="s5"></a>**S5:** [NG-ZORRO introduction and Angular support policy][S5]
- <a id="s6"></a>**S6:** [Spartan installation: Brain/Helm, CDK, Tailwind v4, preset, component generation][S6]
- <a id="s7"></a>**S7:** [Spartan theming: semantic CSS variables and Tailwind registration][S7]
- <a id="s8"></a>**S8:** [PrimeNG installation and individual component imports][S8]
- <a id="s9"></a>**S9:** [PrimeNG styled mode: token tiers, selectors, presets, root font size][S9]
- <a id="s10"></a>**S10:** [PrimeNG configuration: CSP nonce and runtime locale translations][S10]
- <a id="s11"></a>**S11:** [Tailwind v4 source detection, complete class names, `@source`][S11]
- <a id="s12"></a>**S12:** [Angular SSR: browser APIs, `afterNextRender`, request tokens, static output][S12]
- <a id="s13"></a>**S13:** [Angular hydration: DOM constraints, event replay, `withI18nSupport`][S13]
- <a id="s14"></a>**S14:** [Angular security: nonces, static hosting, `autoCsp`, script/style limitations][S14]
- <a id="s15"></a>**S15:** [Angular i18n overview][S15]
- <a id="s16"></a>**S16:** [Angular deployment of multiple locales, SSR/static behavior, Nginx example][S16]
- <a id="s17"></a>**S17:** [Angular merge translations: variants, AOT, missing-translation diagnostics][S17]
- <a id="s18"></a>**S18:** [Transloco quickstart: v9 alpha, runtime loading, asset paths][S18]
- <a id="s19"></a>**S19:** [ngx-translate v18 SSR/prerender and hydration guidance][S19]
- <a id="s20"></a>**S20:** [ngx-translate missing translations and fallback handler][S20]
- <a id="s21"></a>**S21:** [Transloco prefetch user language before bootstrap][S21]
- <a id="s22"></a>**S22:** [Transloco config: fallback, missing handler, retries, re-render][S22]
- <a id="s23"></a>**S23:** [Spartan Angular version support][S23]
- <a id="s24"></a>**S24:** [NG-ZORRO theme customization: CSS/Less and dynamic stylesheet switching][S24]
- <a id="s25"></a>**S25:** [PrimeNG Tailwind integration, plugin versions, layers and dark selector][S25]
- <a id="s26"></a>**S26:** [ngx-translate v18 Angular compatibility and support policy][S26]
- <a id="s27"></a>**S27:** [Spartan dark mode: root `.dark` class][S27]
- <a id="s28"></a>**S28:** [NG-ZORRO internationalization: default locale, `LOCALE_ID`, runtime service][S28]
- <a id="s29"></a>**S29:** [Angular translation files and supported catalog formats][S29]
- <a id="s30"></a>**S30:** [Angular locale-aware data pipes and `LOCALE_ID`][S30]
- <a id="s31"></a>**S31:** [Angular `@angular/localize` package and `--use-at-runtime`][S31]
- <a id="s32"></a>**S32:** [Transloco translation API and load-failure events][S32]
- <a id="s33"></a>**S33:** [Nginx core module: `try_files` and `error_page`][S33]
- <a id="s34"></a>**S34:** [NG-ZORRO dynamic theme (experimental): CSS variables and runtime configuration][S34]
- <a id="s35"></a>**S35:** [NG-ZORRO getting started and `ng add` setup][S35]
- <a id="d0"></a>**D0:** [Accepted design-guidance contract on `prototype/design-contract`][D0]

[S1]: https://angular.dev/guide/i18n
[S2]: https://registry.npmjs.org/@spartan-ng/brain/latest
[S3]: https://registry.npmjs.org/ng-zorro-antd/latest
[S4]: https://registry.npmjs.org/primeng/latest
[S5]: https://ng.ant.design/docs/introduce/en
[S6]: https://spartan.ng/documentation/installation
[S7]: https://spartan.ng/documentation/theming
[S8]: https://primeng.org/installation
[S9]: https://primeng.org/theming/styled
[S10]: https://primeng.org/configuration
[S11]: https://tailwindcss.com/docs/detecting-classes-in-source-files
[S12]: https://angular.dev/guide/ssr
[S13]: https://angular.dev/guide/hydration
[S14]: https://angular.dev/best-practices/security#content-security-policy
[S15]: https://angular.dev/guide/i18n
[S16]: https://angular.dev/guide/i18n/deploy
[S17]: https://angular.dev/guide/i18n/merge
[S18]: https://jsverse.gitbook.io/transloco/getting-started/installation
[S19]: https://ngx-translate.org/recipes/ssr-and-prerender/
[S20]: https://ngx-translate.org/recipes/handle-missing-translations/
[S21]: https://jsverse.gitbook.io/transloco/resources/recipies/prefetch-user-language
[S22]: https://jsverse.gitbook.io/transloco/getting-started/config-options
[S23]: https://spartan.ng/documentation/version-support
[S24]: https://ng.ant.design/docs/customize-theme/en
[S25]: https://primeng.org/tailwind
[S26]: https://ngx-translate.org/getting-started/angular-compatibility/
[S27]: https://spartan.ng/documentation/dark-mode
[S28]: https://ng.ant.design/docs/i18n/en
[S29]: https://angular.dev/guide/i18n/translation-files
[S30]: https://angular.dev/guide/i18n/format-data-locale
[S31]: https://angular.dev/guide/i18n/add-package
[S32]: https://jsverse.gitbook.io/transloco/core-concepts/translation-api
[S33]: https://nginx.org/en/docs/http/ngx_http_core_module.html#try_files
[S34]: https://ng.ant.design/docs/customize-theme-variable/en
[S35]: https://ng.ant.design/docs/getting-started/en
[D0]: https://github.com/davprs/d0/blob/prototype/design-contract/docs/prototypes/design-contract/DECISION.md
