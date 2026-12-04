// SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
// SPDX-License-Identifier: Apache-2.0
import {
  AngularNodeAppEngine,
  createNodeRequestHandler,
  isMainModule,
  writeResponseToNodeResponse,
} from '@angular/ssr/node';
import express from 'express';
import { randomBytes } from 'node:crypto';

const app = express();
// Nginx is the sole public host/proxy trust boundary. Angular still requires
// its matching finite host allowlist; this process has no public listener.
const angularApp = new AngularNodeAppEngine({ allowedHosts: ['127.0.0.1', 'localhost'] });
const locales = [
  { tag: 'en', path: '' }{% if "locale-it" in modules %},
  { tag: 'it', path: '/it' }{% endif %}{% if "locale-de" in modules %},
  { tag: 'de', path: '/de' }{% endif %}{% if "locale-fr" in modules %},
  { tag: 'fr', path: '/fr' }{% endif %}{% if "locale-es" in modules %},
  { tag: 'es', path: '/es' }{% endif %},
];

interface LanguageRange {
  tag: string;
  q: number;
  index: number;
  specificity: number;
}

function languageQuality(parameters: string[]): number | null {
  for (const parameter of parameters) {
    const match = /^\s*q\s*=\s*(0(?:\.\d{0,3})?|1(?:\.0{0,3})?)\s*$/i.exec(parameter);
    if (match) return Number(match[1]);
    if (/^\s*q\s*=/i.test(parameter)) return null;
  }
  return 1;
}

function languageRanges(header: string): LanguageRange[] {
  return header.split(',').flatMap((entry, index) => {
    const parts = entry.trim().split(';');
    const tag = (parts.shift() || '').toLowerCase();
    const q = languageQuality(parts);
    if ((tag !== '*' && !/^[a-z]{1,8}(?:-[a-z0-9]{1,8})*$/i.test(tag)) || q === null) {
      return [];
    }
    return [{ tag, q, index, specificity: tag === '*' ? 0 : tag.split('-').length }];
  });
}

function negotiateLocale(header: string): string {
  if (!header) return '';
  const accepted = languageRanges(header);
  const candidates = locales.flatMap((locale, localeIndex) => {
    const matching = accepted
      .map((range) => ({
        ...range,
        specificity: range.tag === '*'
          ? 0
          : range.tag.split('-')[0] !== locale.tag
            ? -1
            : range.specificity,
      }))
      .filter((range) => range.specificity >= 0)
      .sort((a, b) => b.specificity - a.specificity || a.index - b.index);
    const selected = matching[0];
    if (!selected || selected.q === 0) return [];
    return [{ path: locale.path, q: selected.q, index: selected.index, localeIndex }];
  });
  candidates.sort((a, b) => b.q - a.q || a.index - b.index || a.localeIndex - b.localeIndex);
  return candidates[0]?.path || '';
}

app.disable('x-powered-by');
app.get('/healthz', (_req, res) => {
  res.setHeader('Cache-Control', 'no-store');
  res.type('text/plain').send('ok\n');
});
app.get('/', (req, res, next) => {
  res.setHeader('Vary', 'Accept-Language');
  const locale = negotiateLocale(req.headers['accept-language'] || '');
  if (locale) {
    res.setHeader('Cache-Control', 'no-store');
    res.redirect(307, `${locale}/`);
    return;
  }
  next();
});

// A fresh nonce covers Angular runtime style elements. Only overlay style
// attributes receive the narrow exception; executable inline script stays blocked.
app.use((req, res, next) => {
  const nonce = randomBytes(18).toString('base64');
  req.headers['x-d0-csp-nonce'] = nonce;
  res.setHeader(
    'Content-Security-Policy',
    `default-src 'self'; script-src 'self'; style-src 'self' 'nonce-${nonce}'; style-src-attr 'unsafe-inline'; img-src 'self' data:; font-src 'self' data:; connect-src 'self'; object-src 'none'; base-uri 'self'; frame-ancestors 'none'; form-action 'self'`,
  );
  res.setHeader('Cache-Control', 'no-store');
  angularApp
    .handle(req)
    .then((response) => (response ? writeResponseToNodeResponse(response, res) : next()))
    .catch(next);
});

if (isMainModule(import.meta.url) || process.env['pm_id']) {
  const port = Number(process.env['PORT'] || 8080);
  app.listen(port, () => console.log(`Angular SSR listening on http://0.0.0.0:${port}`));
}

export const reqHandler = createNodeRequestHandler(app);
