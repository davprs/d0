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
import { readFileSync } from 'node:fs';
import { request as httpRequest } from 'node:http';
import { createServer as createHttpsServer } from 'node:https';
import { BlockList, isIP } from 'node:net';
import { join } from 'node:path';

const browserDistFolder = join(import.meta.dirname, '../browser');
const tlsEnabled = process.env['D0_TLS_ENABLED'] === 'true';
const exposureEnabled = process.env['D0_PUBLIC_ORIGINS'] !== undefined;
const publicOrigins = JSON.parse(process.env['D0_PUBLIC_ORIGINS'] || '[]') as string[];
const allowedHosts = new Set(['127.0.0.1', 'localhost']);
const allowedOrigins = new Set(
  publicOrigins.map((origin) => {
    const parsed = new URL(origin);
    allowedHosts.add(parsed.hostname);
    return `${parsed.protocol}//${parsed.host}`.toLowerCase();
  }),
);
function loadNetworks(variable: string): BlockList {
  const networks = new BlockList();
  for (const cidr of JSON.parse(process.env[variable] || '[]') as string[]) {
    const [network, prefixText, extra] = cidr.split('/');
    const family = isIP(network);
    const prefix = Number(prefixText);
    if (
      extra !== undefined ||
      !family ||
      !Number.isInteger(prefix) ||
      prefix < 0 ||
      prefix > (family === 4 ? 32 : 128)
    ) {
      throw new Error(`Invalid ${variable} CIDR: ${cidr}`);
    }
    networks.addSubnet(network, prefix, family === 4 ? 'ipv4' : 'ipv6');
  }
  return networks;
}

const clientNetworks = loadNetworks('D0_EXPOSURE_ALLOWLIST');
const trustedProxyNetworks = loadNetworks('D0_TRUSTED_PROXIES');
const app = express();
const angularApp = new AngularNodeAppEngine({ allowedHosts: [...allowedHosts] });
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

function normalizedAddress(address: string | undefined): string {
  const value = address || '';
  return /^::ffff:\d+\.\d+\.\d+\.\d+$/i.test(value) ? value.slice(7) : value;
}

function clientAddress(remoteAddress: string | undefined, forwardedFor: string | string[] | undefined): string {
  const remote = normalizedAddress(remoteAddress);
  if (!isIP(remote) || !trustedProxyNetworks.check(remote)) return remote;
  const header = Array.isArray(forwardedFor) ? forwardedFor.join(',') : forwardedFor || '';
  const values = header.split(',').map((value) => normalizedAddress(value.trim()));
  if (values.some((value) => !isIP(value))) return remote;
  let address = remote;
  for (let index = values.length - 1; index >= 0; index -= 1) {
    const candidate = values[index];
    if (candidate === undefined) continue;
    address = candidate;
    if (!trustedProxyNetworks.check(address)) break;
  }
  return address;
}

function requestOrigin(host: string | undefined): string | null {
  if (!host) return null;
  try {
    const parsed = new URL(`${tlsEnabled ? 'https' : 'http'}://${host}`);
    return `${parsed.protocol}//${parsed.host}`.toLowerCase();
  } catch {
    return null;
  }
}

app.disable('x-powered-by');
app.use((req, res, next) => {
  if (!exposureEnabled) {
    next();
    return;
  }
  const origin = requestOrigin(req.headers.host);
  const remote = normalizedAddress(req.socket.remoteAddress);
  const address = clientAddress(remote, req.headers['x-forwarded-for']);
  const loopbackHealth = req.path === '/healthz' && ['127.0.0.1', '::1'].includes(address);
  if (
    origin === null ||
    !allowedOrigins.has(origin) ||
    (!loopbackHealth && !clientNetworks.check(address))
  ) {
    res.sendStatus(403);
    return;
  }
  next();
});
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
  res.setHeader('Vary', 'Accept-Language');
  const locale = negotiateLocale(req.headers['accept-language'] || '');
  if (locale) {
    res.setHeader('Cache-Control', 'no-store');
    res.redirect(307, `${locale}/`);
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
    maxAge: 0,
    immutable: false,
    index: false,
    redirect: false,
    setHeaders: (res, path) => {
      const fingerprinted = /-[a-z0-9]{8}\.(?:js|css|woff2?|png|jpe?g|webp|avif|svg)$/i.test(path);
      res.setHeader(
        'Cache-Control',
        fingerprinted ? 'public, max-age=31536000, immutable' : 'no-cache',
      );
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
  const port = Number(process.env['PORT'] || 8080);
  const protocol = tlsEnabled ? 'https' : 'http';
  if (tlsEnabled) {
    const certificate = process.env['D0_TLS_CERTIFICATE_FILE'];
    const privateKey = process.env['D0_TLS_PRIVATE_KEY_FILE'];
    if (!certificate || !privateKey) throw new Error('TLS certificate and private key are required');
    createHttpsServer(
      { cert: readFileSync(certificate), key: readFileSync(privateKey) },
      app,
    ).listen(port, () => console.log(`Angular SSR listening on ${protocol}://0.0.0.0:${port}`));
  } else {
    app.listen(port, () => console.log(`Angular SSR listening on ${protocol}://0.0.0.0:${port}`));
  }
}

export const reqHandler = createNodeRequestHandler(app);
