# Angular rendering and frontend security baseline

- **Issue:** davprs/d0#2
- **Research date:** 2026-12-02
- **Scope:** Current primary-source findings for Angular SSR on Node.js, static Nginx hosting, Tailwind CSS with Spartan NG, Keycloak browser authentication, hydration, CSP, and HTTP security headers.
- **Non-goals:** This report does not select an architecture, pin project dependencies, supply production configuration, or implement d0. “Implications” below are inputs to later design tickets, not decisions.

All web sources were accessed on 2026-12-02. Package versions are a point-in-time registry snapshot, not a proposed lockfile.

## 1. Findings at a glance

1. Angular supports route-level server rendering, client rendering, and build-time prerendering. A fully static build uses `outputMode: "static"` and needs no Node server; prerendered pages cannot contain data specific to the user requesting them. [S1]
2. SSR and unchanged static HTML need different CSP mechanisms. SSR can use a fresh, unpredictable nonce per response; Angular's `security.autoCsp` can hash inline scripts for unchanged static HTML but **cannot be used with SSR**, covers scripts only, and does not solve Angular's inline styles. [S3]
3. A static build without response-time HTML transformation can either use `autoCsp`, or avoid CLI-generated inline scripts and use `script-src 'self'`. In both cases, Angular currently documents `style-src 'self' 'unsafe-inline'` unless a per-response nonce is inserted. This preserves strict script CSP but is not a no-unsafe-inline policy for styles. [S3]
4. Keycloak's JavaScript adapter is a public browser client using Authorization Code flow with PKCE S256 by default. It keeps access and refresh tokens in memory and says they should never be persisted. Exact redirect URIs and web origins are security-sensitive. [S8]
5. The current browser OAuth BCP, RFC 10017, describes BFF, token-mediating backend, and browser-only OAuth client patterns in decreasing order of security. An Angular SSR server is not automatically a BFF; a BFF has explicit OAuth, token, session, and API-forwarding responsibilities. [S9]
6. Keycloak silent SSO and session-status iframes affect `frame-src`, `connect-src`, and the CSP of `silent-check-sso.html`. Third-party-cookie restrictions can disable or degrade these features. A blanket `frame-ancestors 'none'` on the silent-check page would prevent the application from embedding it. [S8]
7. Hydration requires matching server/client DOM and unmodified server HTML. Authentication-dependent branches, DOM-manipulating components, HTML-rewriting middleware, and some CDN features can cause mismatches. [S2]
8. Angular's transfer cache excludes credentialed/authenticated and non-cacheable requests by default, but user-specific endpoints still need explicit review; serialized responses and headers become part of the initial HTML. [S1]

## 2. Version-sensitive snapshot

| Item | Observed current fact | Later verification |
| --- | --- | --- |
| Angular | Documentation built at **22.3.2**; npm `@angular/core` **22.3.2**, `@angular/ssr` **22.3.0**. Angular 22 requires Node `^22.22.3 || ^24.15.0 || ^26.0.0`, TypeScript `>=6.0.0 <6.1.0`, and RxJS `^6.5.3 || ^7.4.0`. [S4][S16] | Recheck the compatibility table and all Angular package versions together when scaffolding and upgrading. |
| Node.js | Node 22, 24, and 26 are listed as LTS; Node 20 is EOL. Node's guidance says production applications should use Active or Maintenance LTS. [S5] | Select a supported runtime that also satisfies the exact Angular release; do not reuse a Node 20 image. |
| Tailwind CSS | Documentation is v4.3; npm `tailwindcss` **4.3.5**. The Angular guide uses `tailwindcss`, `@tailwindcss/postcss`, and `postcss`, with `@import "tailwindcss"`. [S6][S16] | Verify the PostCSS integration against the Angular builder in use. |
| Spartan NG | npm `@spartan-ng/brain` and `@spartan-ng/cli` **1.11.2**. Brain peer ranges include Angular core/common/forms/CDK `>=21 <23` and Tailwind `>=4`. Spartan's policy supports the two latest Angular majors, currently 21 and 22. [S7][S16] | Recheck peer ranges and Spartan's support page on every Angular or Spartan upgrade. |
| Keycloak | JavaScript adapter documentation is available for server **26.8.2**; npm `keycloak-js` **26.2.5**. [S8][S16][S17] | Record server and adapter versions independently and test their combination; do not infer compatibility from matching documentation labels. |
| Nginx | `add_header_inherit merge` first appears in **1.29.3**; older installations use the standard all-or-nothing `add_header` inheritance behavior. [S12] | Inspect the actual container's `nginx -v` and enabled modules rather than assuming current documentation features exist. |

These are latest-version observations, not evidence that every listed latest version forms a tested set.

## 3. Rendering and deployment models

### 3.1 Sourced findings

Angular defines three route rendering modes: [S1]

- **Server (SSR):** Angular renders a populated HTML document for each request.
- **Client (CSR):** the browser renders the application; the host only serves static assets.
- **Prerender (SSG):** Angular emits static HTML at build time.

Server routes can mix these modes. `ng new --ssr` or `ng add @angular/ssr` sets up hybrid rendering. Angular's default setup prerenders the application and generates a server file; `outputMode: "static"` instead emits prerendered route HTML without a server file or Node runtime. The default prerender layout is `<route>/index.html`; `prerender.format: "file"` emits `<route>.html`. [S1]

SSR requires code that does not unconditionally depend on browser globals. Angular recommends browser-only lifecycle hooks or platform-specific providers and specifically warns against `isPlatformBrowser` template branches that render different server/client content. Request, response, and request-context tokens are null during browser rendering, build, SSG, and route extraction. [S1]

Prerendered content must be knowable at build time and cannot be specific to the requesting user. Static HTML can be served by a CDN or file server and is readily cacheable, but this does not make subsequently fetched user data public or cacheable. [S1]

Nginx `try_files` checks files in order and can internally redirect to a fallback URI. This can support application deep links, but the fallback must match the selected rendering model and emitted file layout rather than being copied blindly from a CSR-only example. [S13]

### 3.2 Implications for later tickets

- Treat **Node SSR**, **fully static Nginx**, and **hybrid rendering** as different runtime/topology options, not merely different build flags. A hybrid deployment needs request rendering infrastructure even if most routes are prerendered.
- A static deployment removes the Angular Node request-rendering runtime and its host/proxy attack surface, but browser, dependency, API, Keycloak, and CSP risks remain.
- Route classification must precede caching and authentication design: public build-time content, public request-time content, and user-specific content have different constraints.
- For Nginx, test direct requests to nested routes, trailing-slash behavior, unknown routes, static assets, and authentication callback URLs. Do not route missing assets or API requests to an HTML fallback.
- Container images and health checks need to reflect the actual runtime. A static artifact does not need Node; an SSR artifact does.

## 4. SSR request and server-security boundaries

### 4.1 Sourced findings

Angular's Node integration exposes `AngularNodeAppEngine`, `createNodeRequestHandler`, and a response writer for Node middleware. Route configuration can set static response headers/status codes; `RESPONSE_INIT` can set headers and status dynamically for a request. [S1]

Top-level server providers created with `useValue` survive across requests. A factory provider runs for each incoming request and is the documented mechanism when a fresh value is required. [S1]

Angular validates host and forwarding headers as SSRF protection: [S3]

- `allowedHosts` explicitly allowlists `Host`, forwarded host, and related values; unknown hosts receive `400 Bad Request`.
- Forwarded and `X-Forwarded-*` headers are untrusted and removed by default.
- `trustProxyHeaders` opts into selected forwarded headers and should only be enabled behind a trusted proxy that validates or overwrites them.
- `NG_ALLOWED_HOSTS` and `NG_TRUST_PROXY_HEADERS` are available to the Node app engine.
- Allowing every host is discouraged unless another layer performs strict validation.

Angular's SSR fetch backend has a default 1 MB response-body limit. The documentation warns to keep it as small as possible because buffering increases memory and denial-of-service risk; integrity verification can buffer before Angular enforces that limit. [S1]

### 4.2 Implications for later tickets

- Generate CSP nonces and other request-specific values in request scope, not in a process-wide singleton or build artifact.
- Configure explicit public hosts and define exactly which proxy overwrites forwarding headers. Tests must cover direct and proxied requests.
- Decide header ownership per header. Setting a header in both Node and Nginx can produce duplicates or conflicting CSPs.
- Review SSR outbound calls separately from browser CORS/CSP: server-side HTTP clients are not constrained by the browser's CSP, and browser-held tokens do not automatically authenticate Node-side requests.

## 5. Tailwind CSS and Spartan NG

### 5.1 Sourced findings

Tailwind's Angular guide uses a PostCSS plugin and a global CSS import. Spartan requires Tailwind CSS v4 and uses two layers: [S6][S7]

- **Brain:** installed from npm as accessible primitives.
- **Helm:** component styles/source copied into the application by the CLI for customization.

Spartan also documents Angular CDK as required for overlays and accessibility. Its preset includes `tw-animate-css` and Angular CDK overlay CSS, and its documented setup imports Tailwind layers and the Spartan preset. [S7]

### 5.2 Implications for later tickets

- Compatibility is supported by the observed Angular 22/Tailwind 4/Spartan 1.11.2 metadata, but it is not an integration test. Build and exercise the actual chosen components, especially overlays and accessibility behavior, under both SSR and hydration.
- Copied Helm code becomes application-owned source. Later updates, security review, CSP review, and hydration testing must include that copied code as well as npm dependencies.
- Compiled Tailwind utilities do **not** eliminate Angular component `<style>` elements or critical inline CSS. Styling CSP must therefore be evaluated from rendered output, not inferred from the presence of a static Tailwind stylesheet. [S3]

## 6. Keycloak and browser authentication

### 6.1 Direct browser-client findings

Keycloak requires a client-side application to be a **public client**, because browser code cannot securely hold client credentials. Valid redirect URIs and web origins must be as specific as possible. Production redirect URIs should use HTTPS. [S8][S10]

The adapter: [S8]

- defaults to Authorization Code flow and PKCE `S256`;
- defaults `responseMode` to `fragment`, which Keycloak recommends over `query`;
- stores access and refresh tokens in memory and says never to persist them;
- can send the access token as a bearer token and provides `updateToken()` for refresh;
- should be initialized before the client framework router because initialization can mutate the URL;
- supports full-redirect `login-required` and `check-sso` modes.

Implicit flow returns tokens in the URL and should not be used under RFC 9700; Keycloak's OIDC documentation states this explicitly. [S10][S14]

The adapter's session-status iframe is enabled by default (`checkLoginIframe: true`). Silent `check-sso` loads a hidden iframe and requires a same-origin `silent-check-sso.html` that posts its location back to the parent. Both features depend on third-party cookies. With blocked third-party cookies, session monitoring can be disabled, silent SSO normally falls back to a full redirect, and cross-window logout may not be observed until token refresh. [S8]

### 6.2 Architecture alternatives from current OAuth guidance

RFC 10017 identifies three patterns, in decreasing order of security: [S9]

1. **BFF:** a confidential server-side OAuth client holds tokens in a cookie-backed session and forwards API requests with access tokens.
2. **Token-mediating backend:** a backend handles OAuth responsibilities, while the browser calls resource servers with an access token.
3. **Browser-based OAuth client:** the browser handles OAuth directly as a public client.

The BCP recommends Authorization Code with PKCE for browser applications and explains that malicious JavaScript has the same privileges as legitimate application code. A BFF avoids direct token exposure to browser JavaScript but introduces secure cookie-session and CSRF requirements. [S9]

### 6.3 Implications for later tickets

- Choosing `keycloak-js` is the third pattern above; merely adding Angular SSR does not turn it into a BFF. A BFF/static-host combination is possible but requires a separate backend component.
- For direct browser authentication, server-rendered HTML and Node-side API calls cannot rely on the adapter's in-memory browser tokens. Define which routes are public shells, which data is fetched only in the browser, and whether any server-side identity propagation exists.
- Keep tokens and sensitive identity data out of prerendered HTML, transfer state, logs, error reports, and shared caches. Angular route guards are UX controls, not API authorization.
- Exact application origins, redirect paths, logout behavior, token lifetimes, silent-SSO behavior, and blocked-third-party-cookie behavior need explicit acceptance tests.
- If a cookie-based BFF or other cookie authentication is introduced, CSRF and cookie attributes become a separate design requirement. Angular's XSRF helper only implements the client half of a cookie-to-header scheme. [S3]

## 7. Hydration and transferred data

### 7.1 Sourced findings

Hydration reuses server-rendered DOM and transfers application state/data. It requires the same generated DOM structure on server and client, including Angular whitespace and comment nodes; server HTML must not be altered before hydration. Direct DOM manipulation, invalid HTML, third-party scripts, browser extensions, and CDN HTML rewrites can cause mismatches. `ngSkipHydration` is a scoped workaround that destroys and rerenders the component and is intended as a last resort. [S2]

Angular advises against server/client conditional rendering differences, including `isPlatformBrowser` branches. Browser-specific work can run after render, but it should not change the initial DOM expected by hydration. [S1][S2]

During SSR, `HttpClient` can serialize cached responses into initial HTML for reuse in the browser. Current defaults cache eligible `GET`, `HEAD`, and `QUERY` requests only when they do not contain authorization/cookie headers, do not use credentials, and are not marked `no-store`, `no-cache`, or `private`; responses with `Set-Cookie` are also excluded. Sensitive headers are not included by default. Angular provides global, filtered, and per-request opt-outs and explicitly warns that authentication tokens can leak user-specific data. [S1]

### 7.2 Implications for later tickets

- Keep initial authenticated and unauthenticated DOM deterministic. A browser-only Keycloak initialization can change later state, but it must not make the first client render structurally different from SSR.
- Audit Spartan/CDK overlays and any copied Helm or third-party DOM behavior with hydration enabled.
- Do not mark an entire application `ngSkipHydration` to conceal authentication or library mismatches; diagnose the differing DOM.
- Explicitly filter user-specific API endpoints from transfer cache and inspect the emitted HTML for sensitive data. Defaults are safeguards, not proof that every response is safe to serialize.
- If Nginx SSI, a CDN, or an edge function inserts CSP nonces, the transformation must preserve Angular's DOM markers and must not perform unrelated HTML minification/rewriting.

## 8. Strict CSP in SSR and static modes

### 8.1 Shared controls and Keycloak additions

Angular sanitizes untrusted template values by default, recommends AOT in production, and describes CSP and Trusted Types as additional DOM-level defenses. CSP is defense in depth, not a substitute for avoiding unsafe DOM APIs and `bypassSecurityTrust*` misuse. [S3][S15]

OWASP's strict-policy model uses nonce- or hash-based `script-src`, optionally with `'strict-dynamic'`, plus `object-src 'none'` and a restrictive `base-uri`. It prefers HTTP-header delivery because meta CSP cannot provide framing protection, sandboxing, or report endpoints. Multiple delivered policies are all enforced. [S15][S3]

A later application-specific policy needs to account for:

- `connect-src`: application APIs and the Keycloak origin for token/discovery/userinfo requests;
- `frame-src`: the Keycloak origin when its session iframe is used, and the application origin if needed for the silent-check iframe;
- `frame-ancestors`: who may embed each application document, independent of `frame-src`;
- `img-src`, `font-src`, `style-src`, and any required `data:`/blob sources based on observed application output;
- `form-action`, `object-src 'none'`, and `base-uri`;
- Trusted Types policies required by Angular features actually in use (`angular`, and potentially `angular#bundler` for lazy chunks). [S3][S15]

A top-level Keycloak login navigation is not itself a fetch governed only by `connect-src`; do not mistake a working redirect for complete CSP compatibility. Test the full code exchange, refresh, logout, and iframe flows.

### 8.2 SSR on Node

Angular documents two nonce delivery mechanisms: `ngCspNonce` on the root element or the `CSP_NONCE` injection token. The same fresh, unpredictable value must authorize Angular-generated styles and any inline scripts in the CSP header. Nonces must be unique per request and not guessable. Critical CSS inlining cannot be combined with `CSP_NONCE`; Angular points to `ngCspNonce` or static-only `autoCsp` for that feature. [S3]

**Caching constraint:** Angular warns that generating a nonce at an origin behind a caching CDN can reuse one value across visitors. Nonce-bearing HTML therefore needs a response transformation/cache design that cannot serve a reused nonce as though it were fresh. [S3]

**SSR implication:** generate and inject the nonce in request scope, propagate exactly the same value to `RESPONSE_INIT`/response headers and Angular, and test repeated requests through every cache layer. `autoCsp` is explicitly unavailable with SSR. [S3]

### 8.3 Unchanged static HTML on Nginx

Angular documents three relevant approaches: [S3]

| Approach | Script CSP | Style CSP and limitations |
| --- | --- | --- |
| `security.autoCsp: true` | CLI hashes inline scripts, emits a loader and a meta `script-src` policy using hashes and `'strict-dynamic'`; HTML remains cacheable. | Scripts only. Set `style-src` separately; without per-response nonces Angular documents `style-src 'self' 'unsafe-inline'`. Do not also send `default-src` or `script-src` in the HTTP header, because all policies are enforced. `frame-ancestors`, reporting, and sandbox still require HTTP headers. Not usable with SSR. |
| Avoid CLI inline scripts | Disable critical CSS inlining and leave subresource integrity disabled, then `script-src 'self'` can authorize external bundles. | Angular runtime component styles and any critical inline CSS still need authorization; without a nonce, documented fallback is `style-src 'self' 'unsafe-inline'`. There are performance and SRI trade-offs. |
| Response-time placeholder replacement | Build with an `ngCspNonce` placeholder and replace it through SSI/ESI/edge processing while generating the matching CSP nonce for each response. | Can cover Angular styles and inline scripts, but the HTML is no longer an unchanged static response. Requires a cryptographically suitable fresh nonce, coordinated header/body replacement, cache isolation, and hydration-safe transformation. Never hard-code one static nonce. |

Thus, “strict CSP in both modes” is feasible for **script execution** with stock static output, but a policy that forbids every inline style needs per-response transformation or a separately verified alternative; Tailwind alone does not provide it.

### 8.4 The silent-check document is a special case

Keycloak's sample `silent-check-sso.html` contains an inline script and is loaded by the application in an iframe. [S8]

Implications:

- The main application's `frame-ancestors 'none'` must not be copied indiscriminately to this document; same-origin embedding requires an appropriate value such as `frame-ancestors 'self'` if silent SSO is enabled.
- Its inline script needs an exact hash or response nonce, or the equivalent behavior must be delivered by an allowed external script. Angular CLI `autoCsp` processing of the application `index.html` should not be assumed to cover a hand-maintained auxiliary HTML file.
- Its CSP can be much narrower than the main application's, but must be tested as a framed document. Full login redirects remain a separate flow and should work if iframe-based SSO is disabled or unavailable.

## 9. Security headers and Nginx delivery

### 9.1 Sourced findings

OWASP's header guidance includes: [S11]

- `X-Content-Type-Options: nosniff` with correct content types;
- an explicit `Referrer-Policy`, with `strict-origin-when-cross-origin` as its general recommendation;
- CSP `frame-ancestors` instead of relying on legacy `X-Frame-Options`;
- a restrictive `Permissions-Policy` for unused browser features;
- HSTS only after HTTPS behavior is correct, with separate caution around long durations, subdomains, and preload;
- `Cache-Control: no-store` for sensitive responses and `private` only when user-specific non-shared caching is intended;
- avoid `X-XSS-Protection`, HPKP, and unnecessary server/`X-Powered-By` disclosure;
- evaluate COOP, COEP, and CORP according to resource and browsing-context requirements rather than treating them as consequence-free headers.

Nginx `add_header` applies only to listed successful/redirect status codes unless `always` is present. Standard inheritance imports parent headers only when the child level has **no** `add_header` directives of its own. A single location-specific cache header can therefore drop all inherited security headers on older/current-standard behavior. `add_header_inherit merge` is available starting with Nginx 1.29.3. [S12][S11]

### 9.2 Implications for later tickets

- Define a common security-header baseline, then explicitly document route/document exceptions such as `silent-check-sso.html` and any intended embedding.
- Assign each header to one layer. If Nginx proxies SSR responses, prevent duplicate/conflicting upstream and proxy headers.
- Use `always` where headers must also appear on errors and test that behavior.
- Separate immutable fingerprinted asset caching from HTML caching. Sensitive SSR responses need deliberate `no-store`/private/shared-cache semantics; `no-cache` permits storage and only requires revalidation. [S11]
- HSTS belongs at the HTTPS-serving edge after domain/subdomain readiness is known. COEP/COOP/CORP need compatibility tests with Keycloak and every cross-origin resource, not blanket adoption.

## 10. Verification guidance for implementation tickets

1. **Version/build matrix:** record resolved dependency and container versions; run production SSR and static builds with the intended Node, Angular, Tailwind, Spartan, and Keycloak versions.
2. **Rendering routes:** test SSR, prerendered, CSR-fallback, unknown, and deep-link routes directly, including trailing slashes and refresh after Keycloak redirects.
3. **CSP in enforce mode:** exercise initial load, lazy routes, overlays, login, code exchange, token refresh, logout, silent SSO if enabled, and blocked-third-party-cookie behavior. Fail on unexpected console violations; use report-only only as a preliminary rollout aid. [S15]
4. **Nonce/cache tests:** if nonces are used, confirm different unpredictable values across responses, identical header/body values, no cross-request reuse, and safe behavior at browser, Nginx, CDN, and shared caches.
5. **Static-artifact inspection:** inspect every emitted HTML file, including the silent-check page, for inline scripts/styles and compare them with the delivered policy. Confirm `autoCsp` is never enabled for an SSR build.
6. **Header coverage:** inspect successful responses, redirects, 400/404/500 responses, assets, SSR HTML, static HTML, and callback documents. Detect missing, duplicate, and contradictory headers, including after Nginx location-specific directives.
7. **Hydration:** enable development hydration diagnostics, inspect Angular DevTools, and test through production HTML middleware/CDN behavior. Review authentication state transitions and copied/third-party components for DOM mismatches. [S2]
8. **Data exposure:** search SSR HTML and transfer state for tokens, cookies, personal data, sensitive headers, and user-specific API responses; verify cache opt-outs and `Cache-Control` behavior.
9. **SSR request security:** test allowed/disallowed hosts, spoofed forwarded headers, proxy behavior, request isolation, and response-size/resource limits.
10. **Authorization boundaries:** verify APIs independently reject missing, expired, wrong-audience, and insufficient-scope tokens; do not treat hidden UI or route guards as authorization.

## 11. Open questions for later design tickets

1. Which routes truly need request-time SSR, which are public prerendered content, and which should remain CSR? Is one hybrid deployment actually required?
2. Is direct `keycloak-js` public-client authentication acceptable for the threat model, or is a BFF/token-mediating backend required? If a BFF is considered, where does it run for both SSR and static deployments?
3. Does authenticated SSR need user-specific data on the first response, or can SSR emit a public shell and fetch protected data only after browser authentication?
4. Is `style-src 'unsafe-inline'` acceptable for unchanged static hosting, or is per-response nonce transformation a hard requirement? How does that requirement interact with CDN caching?
5. Will the application use critical CSS inlining, subresource integrity, lazy loading, Trusted Types, or incremental hydration? Each changes CSP/build verification requirements.
6. Are Keycloak silent SSO and session-status iframes required, or can the design use full redirects and token-driven state? What logout latency is acceptable when third-party cookies are blocked?
7. What exact Keycloak server/client versions, issuer URLs, redirect URIs, web origins, API audiences/scopes, token lifetimes, and realm policies will be supported?
8. Which component is the single owner of each response header, and which Nginx version/configuration inheritance behavior will the image provide?
9. What cache layers will exist, and what are the rules for public HTML, nonce-bearing HTML, authenticated HTML, APIs, and fingerprinted assets?
10. Which external APIs, fonts, images, reporting endpoints, and browser features must CSP, CORS, COOP/COEP/CORP, and Permissions-Policy accommodate?
11. Can every auxiliary HTML document, especially `silent-check-sso.html`, receive its own tested CSP without breaking same-origin framing?
12. What SSR outbound response-size, timeout, host allowlist, proxy trust, and denial-of-service limits are required by the deployment environment?

## Sources

All accessed 2026-12-02.

- **[S1]** Angular, [Server and hybrid rendering](https://angular.dev/guide/ssr), including routing, static output, request/response tokens, transfer cache, and Node integration.
- **[S2]** Angular, [Hydration](https://angular.dev/guide/hydration).
- **[S3]** Angular, [Security](https://angular.dev/best-practices/security), including CSP, static hosting, Trusted Types, XSRF, host validation, and proxy trust.
- **[S4]** Angular, [Version compatibility](https://angular.dev/reference/versions).
- **[S5]** Node.js, [Releases](https://nodejs.org/en/about/previous-releases).
- **[S6]** Tailwind CSS, [Install Tailwind CSS with Angular](https://tailwindcss.com/docs/installation/framework-guides/angular).
- **[S7]** Spartan NG, [Installation](https://spartan.ng/documentation/installation) and [Angular Version Support](https://spartan.ng/documentation/version-support).
- **[S8]** Keycloak, [JavaScript adapter](https://www.keycloak.org/securing-apps/javascript-adapter).
- **[S9]** IETF, [RFC 10017: OAuth 2.0 for Browser-Based Applications](https://datatracker.ietf.org/doc/html/rfc10017), especially sections 4–9.
- **[S10]** Keycloak, [Securing applications and services with OpenID Connect](https://www.keycloak.org/securing-apps/oidc-layers), including grant and redirect-URI recommendations.
- **[S11]** OWASP, [HTTP Security Response Headers Cheat Sheet](https://cheatsheetseries.owasp.org/cheatsheets/HTTP_Headers_Cheat_Sheet.html).
- **[S12]** Nginx, [`ngx_http_headers_module`: `add_header` and `add_header_inherit`](https://nginx.org/en/docs/http/ngx_http_headers_module.html#add_header).
- **[S13]** Nginx, [`ngx_http_core_module`: `try_files`](https://nginx.org/en/docs/http/ngx_http_core_module.html#try_files).
- **[S14]** IETF, [RFC 9700: Best Current Practice for OAuth 2.0 Security](https://datatracker.ietf.org/doc/html/rfc9700).
- **[S15]** OWASP, [Content Security Policy Cheat Sheet](https://cheatsheetseries.owasp.org/cheatsheets/Content_Security_Policy_Cheat_Sheet.html).
- **[S16]** npm registry first-party package metadata: [`@angular/core` 22.3.2](https://www.npmjs.com/package/@angular/core/v/22.3.2), [`@angular/ssr` 22.3.0](https://www.npmjs.com/package/@angular/ssr/v/22.3.0), [`tailwindcss` 4.3.5](https://www.npmjs.com/package/tailwindcss/v/4.3.5), [`@spartan-ng/brain` 1.11.2](https://www.npmjs.com/package/@spartan-ng/brain/v/1.11.2), [`@spartan-ng/cli` 1.11.2](https://www.npmjs.com/package/@spartan-ng/cli/v/1.11.2), and [`keycloak-js` 26.2.5](https://www.npmjs.com/package/keycloak-js/v/26.2.5).
- **[S17]** Keycloak, [Downloads](https://www.keycloak.org/downloads).
