// PROTOTYPE: serve unchanged dist-static browser files with the accepted static CSP.
import express from 'express';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const root = dirname(dirname(fileURLToPath(import.meta.url)));
const browser = join(root, 'dist-static', 'ng-zorro-themes', 'browser');
const app = express();

app.use((_req, res, next) => {
  res.setHeader(
    'Content-Security-Policy',
    "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; font-src 'self' data:; connect-src 'self'; object-src 'none'; base-uri 'self'; frame-ancestors 'none'; form-action 'self'",
  );
  res.setHeader('X-Content-Type-Options', 'nosniff');
  next();
});

app.use(
  express.static(browser, {
    index: 'index.html',
    redirect: false,
    maxAge: '1y',
    setHeaders: (res, path) => {
      if (path.endsWith('.html') || path.endsWith('theme-bootstrap.js')) {
        res.setHeader('Cache-Control', 'no-cache');
      }
    },
  }),
);

app.use((req, res, next) => {
  if (req.method !== 'GET' && req.method !== 'HEAD') {
    return next();
  }
  res.setHeader('Cache-Control', 'no-cache');
  res.sendFile(join(browser, 'index.html'));
});

const port = process.env['PORT'] || 4202;
app.listen(port, () =>
  console.log(`Unchanged static output listening on http://localhost:${port}`),
);
