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
import { request as httpRequest } from 'node:http';
import { join } from 'node:path';

const browserDistFolder = join(import.meta.dirname, '../browser');
const allowedHosts = new Set(['127.0.0.1', 'localhost']);
const publicOrigins = JSON.parse(process.env['D0_PUBLIC_ORIGINS'] || '[]') as string[];
for (const origin of publicOrigins) allowedHosts.add(new URL(origin).hostname);
const app = express();
const angularApp = new AngularNodeAppEngine({ allowedHosts: [...allowedHosts] });

app.disable('x-powered-by');
app.use((_req, res, next) => {
  res.setHeader('X-Content-Type-Options', 'nosniff');
  res.setHeader('Referrer-Policy', 'no-referrer');
  res.setHeader('Cross-Origin-Opener-Policy', 'same-origin');
  res.setHeader('Permissions-Policy', 'camera=(), microphone=(), geolocation=(), payment=(), usb=()');
  next();
});
app.get('/healthz', (_req, res) => {
  res.setHeader('Cache-Control', 'no-store');
  res.type('text/plain').send('ok\n');
});
app.get('/', (req, res, next) => {
  const locale = req.acceptsLanguages([
    'en'{% if "locale-it" in modules %}, 'it'{% endif %}{% if "locale-de" in modules %}, 'de'{% endif %}{% if "locale-fr" in modules %}, 'fr'{% endif %}{% if "locale-es" in modules %}, 'es'{% endif %},
  ]);
  if (locale && locale !== 'en') {
    res.setHeader('Cache-Control', 'no-store');
    res.setHeader('Vary', 'Accept-Language');
    res.redirect(307, `/${locale}/`);
    return;
  }
  next();
});
app.use('/api', (req, res) => {
  const host = process.env['D0_SERVICE_API_HOST'] || 'api';
  const upstream = httpRequest(
    {
      host,
      port: 8000,
      path: req.originalUrl,
      method: req.method,
      headers: { ...req.headers, host },
    },
    (response) => {
      res.status(response.statusCode || 502);
      for (const [name, value] of Object.entries(response.headers)) {
        if (!['connection', 'keep-alive', 'transfer-encoding'].includes(name) && value) {
          res.setHeader(name, value);
        }
      }
      response.pipe(res);
    },
  );
  upstream.setTimeout(30_000, () => upstream.destroy(new Error('API request timed out')));
  upstream.on('error', () => {
    if (res.headersSent) {
      res.destroy();
      return;
    }
    res.sendStatus(502);
  });
  req.pipe(upstream);
});
app.use(
  express.static(browserDistFolder, {
    maxAge: '1y',
    immutable: true,
    index: false,
    redirect: false,
    setHeaders: (res, path) => {
      if (path.endsWith('theme-bootstrap.js') || path.endsWith('.html')) {
        res.setHeader('Cache-Control', 'no-cache');
      }
    },
  }),
);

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
  const port = process.env['PORT'] || 8080;
  app.listen(port, (error) => {
    if (error) throw error;
    console.log(`Angular SSR listening on http://0.0.0.0:${port}`);
  });
}

export const reqHandler = createNodeRequestHandler(app);
