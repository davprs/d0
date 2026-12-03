# Throwaway NG-ZORRO stable dual-theme prototype

This prototype answers davprs/d0#24. It is **not a d0 implementation and does not choose a visual identity**. The probe uses stock NG-ZORRO colors to verify a stable system/light/dark mechanism for Angular SSR and unchanged prerendered output.

## Result

The mechanism passed all 15 Playwright checks in both SSR and static modes. The final static run used Nginx 1.30.2 to serve the emitted files without transforming them. Browser checks found no hydration errors, unexpected console errors, or enforced-CSP violations. The intentionally aborted-bootstrap tests each log the expected `net::ERR_FAILED` resource error and then verify light fallback and manual recovery.

Evidence is in [`evidence/`](evidence/):

- [`build.log`](evidence/build.log): successful production SSR and static builds.
- [`playwright.log`](evidence/playwright.log): final **15 passed** run.
- [`results.json`](evidence/results.json): per-test status, CSP/console results, and computed-style snapshots.
- [`artifacts.json`](evidence/artifacts.json): artifact hashes/sizes, HTML script inspection, and output-mode checks.
- [`ssr-first-paint-dark.png`](evidence/ssr-first-paint-dark.png) and [`static-first-paint-dark.png`](evidence/static-first-paint-dark.png): dark rendering while Angular's main bundle is deliberately blocked.
- [`nginx-headers.txt`](evidence/nginx-headers.txt): direct `200` response and enforced CSP for `/forms/deep`.

Environment for the recorded run: Linux x64, Node 22.22.3, Angular CLI 22.3.0, Angular 22.3.2, NG-ZORRO 22.2.1, and Google Chrome 156.0.8078.47 through Playwright.

## Mechanism

### 1. Compile both stable themes locally

[`scripts/build-themes.mjs`](scripts/build-themes.mjs) independently compiles these stable NG-ZORRO Less entry points:

- `ng-zorro-antd.less`
- `ng-zorro-antd.dark.less`

The light CSS remains unscoped as the fallback. A PostCSS pass prefixes dark selectors with `html[data-theme='dark']`. `html` and `body` selectors receive special handling so the global background and text rules also switch; body-attached CDK/NG-ZORRO portals remain descendants of the themed root. Both outputs are bundled into one generated local stylesheet imported by `src/styles.less`.

There is no runtime Less compilation, external theme URL, experimental NG-ZORRO variable theme, or product-specific palette. The generated CSS is intentionally ignored and reproducible from the locked dependencies.

### 2. Resolve the theme before first paint

[`public/theme-bootstrap.js`](public/theme-bootstrap.js) is a small parser-blocking, same-origin external script in `src/index.html`. Before Angular starts it:

1. Reads `prototype.theme` from local storage.
2. Accepts only `system`, `light`, or `dark`; missing/corrupt/blocked storage falls back to `system`.
3. Resolves `system` through `prefers-color-scheme`, with light as the failure fallback.
4. Changes only `<html>`: `data-theme`, `data-theme-preference`, and `data-theme-ready`.

`color-scheme` is supplied by the compiled CSS, not an inline style. If the bootstrap request fails, the source HTML remains stable light; a manual selection can still initialize the controller.

### 3. Preserve hydration, then reconcile

[`src/app/theme.ts`](src/app/theme.ts) keeps SSR and the first client render neutral (`system`/light), then uses `afterNextRender` to read the root attributes selected by the early bootstrap. This avoids reading browser-only state during server rendering or the hydration-critical render.

After reconciliation, the controller listens for OS color-scheme and cross-tab storage changes. Explicit light/dark choices override the OS; `system` follows it. Persistence failures leave the in-memory choice usable.

Every visual switch is one `data-theme` mutation on `<html>`. Application components and body-attached overlays consume the already-loaded scoped rules together; no stylesheet is fetched during a switch.

### 4. Keep static HTML and SSR CSP distinct

| Policy           | SSR                                | Static/prerendered                               |
| ---------------- | ---------------------------------- | ------------------------------------------------ |
| Scripts          | `script-src 'self'`                | `script-src 'self'`                              |
| Style elements   | `style-src 'self' 'nonce-<fresh>'` | `style-src 'self' 'unsafe-inline'`               |
| Style attributes | `style-src-attr 'unsafe-inline'`   | Covered by `style-src 'unsafe-inline'`           |
| HTML caching     | `Cache-Control: no-store`          | `Cache-Control: no-cache` in the prototype hosts |

For SSR, [`src/server.ts`](src/server.ts) generates a fresh nonce per document request. [`src/app/app.config.ts`](src/app/app.config.ts) passes it to Angular's `CSP_NONCE` provider and mirrors it to a root data attribute outside the hydrated component subtree so browser-side style reinsertion uses the same nonce. Static prerendering has no request and emits no nonce.

The SSR `style-src-attr 'unsafe-inline'` exception is intentionally narrow: CDK/NG-ZORRO overlays set positioning style attributes, which a style-element nonce does not authorize. It does not permit inline script. Static output uses the accepted broader inline-style policy. Angular's inert `application/json` transfer-state element is present; executable inline scripts are absent.

Critical CSS inlining is disabled in both configurations. Otherwise Angular/Beasties emits an inline activation script and a print-media stylesheet dependency incompatible with static `script-src 'self'`.

Angular 22.3 enables incremental hydration by default, which also pulls in event replay and its inline bootstrap. `provideClientHydration(withNoIncrementalHydration())` explicitly selects ordinary full hydration in both modes. This preserves DOM reuse without requiring an inline event-replay script.

## What was verified

For **each of SSR and static**, the browser suite in [`tests/themes.spec.ts`](tests/themes.spec.ts) verifies:

- Stored dark theme is fully painted while the Angular main bundle is delayed: dark body, primary action, form controls, and status surfaces are present before Angular.
- The SSR/prerendered selector text remains neutral before Angular and reconciles afterward; a marker placed on the server DOM node survives hydration.
- Missing storage follows the OS, explicit preferences override OS changes, `system` follows OS changes, and explicit choices survive reload.
- Corrupt storage falls back to system and can be repaired; thrown storage APIs still permit in-memory light/dark selection.
- A blocked bootstrap leaves stable light and permits manual recovery.
- Focus rings and disabled/invalid/success/error states are present in both themes.
- An open select switches on an OS change; an open dialog switches on an explicit change; an open tooltip switches on an OS change.
- Elevated surfaces use the stock tokens rather than assuming every control has the same background: light select/dialog surfaces are `rgb(255, 255, 255)`, dark ones are `rgb(31, 31, 31)`, and the stock dark input is transparent.
- Theme switches issue zero stylesheet requests and produce no mixed light/dark snapshots.
- Cross-tab storage events synchronize the preference.

The response/artifact test additionally verifies fresh SSR nonces, matching nonce attributes, no executable inline scripts, SSR `no-store`, SSG markers, no static nonce, no event-replay bootstrap, and byte-identical served/emitted HTML at `/` and `/forms/deep`.

The final static run used [`nginx.static.conf`](nginx.static.conf). Its `try_files $uri $uri/index.html /index.html` serves a prerendered deep link directly; using `$uri/` instead caused an unwanted trailing-slash redirect during verification.

## Output cost

Measured by the recorded production builds and [`artifacts.json`](evidence/artifacts.json):

| Item                                 | Result                                                                         |
| ------------------------------------ | ------------------------------------------------------------------------------ |
| Combined theme CSS                   | 1,273,071 bytes raw                                                            |
| Combined CSS transfer                | 82.68 kB Angular estimated transfer; 142,057 bytes with local gzip measurement |
| Browser initial total                | 2.05 MB raw / 274.23 kB Angular estimated transfer                             |
| Early bootstrap                      | 936 bytes raw                                                                  |
| Static HTML at `/` and `/forms/deep` | 13,397 bytes each; identical SHA-256                                           |
| Static deployable output             | `browser/` only; no `server/` directory                                        |
| Prerendered routes                   | 2                                                                              |

This is deliberately a correctness prototype, not a bundle-size proposal. Shipping both complete themes duplicates most component CSS and is the main measured cost.

## Reproduce

Use Node 22.22.3 or another version supported by Angular 22. The commands below explicitly use the recorded Node version because the host's default Node was below Angular's floor.

```bash
cd prototypes/ng-zorro-themes
npm ci

npm exec --yes --package=node@22.22.3 -- node ./scripts/build-themes.mjs
npm exec --yes --package=node@22.22.3 -- node ./node_modules/@angular/cli/bin/ng.js build --configuration production
npm exec --yes --package=node@22.22.3 -- node ./node_modules/@angular/cli/bin/ng.js build --configuration static
npm exec --yes --package=node@22.22.3 -- node ./scripts/inspect-build.mjs > evidence/artifacts.json
```

Run the complete suite (Playwright starts SSR on 4201 and the unchanged-output Express host on 4202 if they are not already running):

```bash
npm exec --yes --package=node@22.22.3 -- node ./node_modules/@playwright/test/cli.js test
```

Chrome defaults to `/usr/bin/google-chrome`; set `CHROME_PATH` to override it. With a suitable Node on `PATH`, the shorter package scripts are `npm run build`, `npm test`, `npm run serve:ssr`, and `npm run serve:static`.

To repeat the final Nginx static-host check without bind mounts, copy the exact files into a throwaway container and then run the suite while port 4202 is occupied by Nginx:

```bash
docker create --name d0-ng-zorro-themes-nginx -p 127.0.0.1:4202:4202 nginx:stable-alpine
tar -cf - -C dist-static/ng-zorro-themes/browser . | docker cp - d0-ng-zorro-themes-nginx:/usr/share/nginx/html/
tar -cf - --transform='s/nginx.static.conf/theme.conf/' nginx.static.conf | docker cp - d0-ng-zorro-themes-nginx:/etc/nginx/conf.d/
docker start d0-ng-zorro-themes-nginx
curl -D evidence/nginx-headers.txt http://127.0.0.1:4202/forms/deep -o /tmp/ng-zorro-deep.html
cmp /tmp/ng-zorro-deep.html dist-static/ng-zorro-themes/browser/forms/deep/index.html
npm exec --yes --package=node@22.22.3 -- node ./node_modules/@playwright/test/cli.js test
docker stop d0-ng-zorro-themes-nginx
docker rm d0-ng-zorro-themes-nginx
```

The image's unrelated default server remains on internal port 80; `theme.conf` supplies the tested server on port 4202.

## Limitations and remaining decisions

- **No event replay or incremental hydration.** Full hydration reuses the DOM, but interactions before hydration are not replayed. A future requirement for either feature needs a separate CSP-compatible design, especially for static output.
- **Chromium only.** No Firefox, WebKit/Safari, mobile-device, accessibility, or visual-regression matrix was run. Focus and component states were checked programmatically, not certified for accessibility.
- **Representative probe only.** Forms, buttons, checkbox, switch, tags, alerts, select, tooltip, and modal are covered; the complete NG-ZORRO catalog and d0's real components are not.
- **CSS size needs a production decision.** Options such as component-aware pruning or a different token architecture require their own correctness and CSP verification; this prototype does not choose one.
- **Bootstrap blocks parsing briefly.** It prevents an incorrect first paint but adds a same-origin request before parsing continues. Its failure behavior is tested, not its performance budget on a production network.
- **Selector coverage is build-specific.** The prefixing rules cover the generated stable NG-ZORRO CSS, including tested global and portal rules. Future custom/global selectors and dependency upgrades need regression checks.
- **SSR requires nonce-aware hosting.** Responses must remain `no-store`, preserve the per-request nonce, and allow the narrow style-attribute exception for overlay positioning. Static hosting must add the response CSP; HTML alone does not enforce it.
- **Product decisions remain open:** the real storage key, selector UI and copy, default fallback policy, transition behavior, custom palette/visual identity, supported browser matrix, and whether the measured dual-CSS cost is acceptable.
