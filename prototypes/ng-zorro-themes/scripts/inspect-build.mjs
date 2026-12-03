// PROTOTYPE: record deployable artifact sizes/hashes and generated HTML CSP properties.
import { createHash } from 'node:crypto';
import { existsSync } from 'node:fs';
import { readFile, readdir } from 'node:fs/promises';
import { dirname, join, relative } from 'node:path';
import { fileURLToPath } from 'node:url';
import { gzipSync } from 'node:zlib';

const root = dirname(dirname(fileURLToPath(import.meta.url)));

async function filesUnder(directory) {
  const entries = await readdir(directory, { withFileTypes: true });
  const nested = await Promise.all(
    entries.map(async (entry) => {
      const path = join(directory, entry.name);
      return entry.isDirectory() ? filesUnder(path) : [path];
    }),
  );
  return nested.flat();
}

async function inspectBrowser(directory) {
  const files = await Promise.all(
    (await filesUnder(directory)).map(async (path) => {
      const bytes = await readFile(path);
      return {
        path: relative(directory, path),
        bytes: bytes.length,
        gzipBytes: gzipSync(bytes).length,
        sha256: createHash('sha256').update(bytes).digest('hex'),
      };
    }),
  );
  return files.sort((a, b) => a.path.localeCompare(b.path));
}

async function packageVersion(name) {
  const path = join(root, 'node_modules', name, 'package.json');
  return JSON.parse(await readFile(path, 'utf8')).version;
}

async function inspectHtml(path) {
  const html = await readFile(path, 'utf8');
  const scripts = [...html.matchAll(/<script\b([^>]*)>/g)].map((match) => match[1]);
  return {
    bytes: Buffer.byteLength(html),
    sha256: createHash('sha256').update(html).digest('hex'),
    serverContext: /ng-server-context="([^"]+)"/.exec(html)?.[1] ?? null,
    externalScripts: scripts.filter((attributes) => attributes.includes('src=')),
    executableInlineScripts: scripts.filter(
      (attributes) => !attributes.includes('src=') && !attributes.includes('application/json'),
    ),
    hasEventReplayBootstrap: html.includes('ng-event-dispatch-contract'),
    hasCriticalCssActivation: html.includes('data-beasties'),
    hasCspNonceAttribute: html.includes('data-csp-nonce'),
  };
}

const staticBrowser = join(root, 'dist-static', 'ng-zorro-themes', 'browser');
const ssrBrowser = join(root, 'dist', 'ng-zorro-themes', 'browser');
const result = {
  generatedAt: new Date().toISOString(),
  node: process.version,
  versions: {
    angularCli: await packageVersion('@angular/cli'),
    angularCore: await packageVersion('@angular/core'),
    ngZorro: await packageVersion('ng-zorro-antd'),
  },
  ssr: {
    browserFiles: await inspectBrowser(ssrBrowser),
    hasServerDirectory: existsSync(join(root, 'dist', 'ng-zorro-themes', 'server')),
  },
  static: {
    browserFiles: await inspectBrowser(staticBrowser),
    hasServerDirectory: existsSync(join(root, 'dist-static', 'ng-zorro-themes', 'server')),
    rootHtml: await inspectHtml(join(staticBrowser, 'index.html')),
    deepHtml: await inspectHtml(join(staticBrowser, 'forms', 'deep', 'index.html')),
  },
};

console.log(JSON.stringify(result, null, 2));
