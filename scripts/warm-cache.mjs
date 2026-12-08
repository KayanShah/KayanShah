#!/usr/bin/env node
// Pre-renders every gh.kayanshah.com card and badge in README.md, after
// bump-cache.mjs has given them new URLs and before the README is pushed.
//
// Why: GitHub's image proxy (Camo) only waits a few seconds for an image.
// Some cards (Productive Time especially) take 10+ seconds to render cold,
// so the first request for a freshly bumped URL timed out and showed a
// broken image. Fetching each URL here first means Vercel's CDN already holds
// a finished card by the time Camo asks for it.
//
// Usage: node scripts/warm-cache.mjs

import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';

const root = join(dirname(fileURLToPath(import.meta.url)), '..');
const readme = readFileSync(join(root, 'README.md'), 'utf8');

const urls = [...new Set(
  [...readme.matchAll(/https:\/\/gh\.kayanshah\.com\/[^\s"'<>)]+/g)]
    .map((m) => m[0].replace(/&amp;/g, '&'))
    // Images only: skip links to the tools' builder pages, which end in '/'.
    .filter((u) => !u.endsWith('/')),
)];

const ATTEMPTS = 4;
const TIMEOUT_MS = 60_000;
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function warm(url) {
  for (let attempt = 1; attempt <= ATTEMPTS; attempt++) {
    const started = Date.now();
    try {
      const res = await fetch(url, { signal: AbortSignal.timeout(TIMEOUT_MS) });
      const type = res.headers.get('content-type') ?? '';
      const body = await res.text();
      const seconds = ((Date.now() - started) / 1000).toFixed(1);
      const isError = !res.ok || !type.startsWith('image/') || /ERROR!!!|Something unexpected happened/.test(body);
      if (!isError) {
        console.log(`ok    ${seconds}s  ${url}`);
        return true;
      }
      console.log(`retry ${seconds}s  (${res.status} ${type}) ${url}`);
    } catch (err) {
      console.log(`retry (${err.name}) ${url}`);
    }
    if (attempt < ATTEMPTS) await sleep(10_000 * attempt);
  }
  return false;
}

const results = await Promise.all(urls.map(warm));
const failed = urls.filter((_, i) => !results[i]);
console.log(`Warmed ${urls.length - failed.length}/${urls.length} card URLs.`);
// Don't block the bump on one bad card: error cards are no longer cached, so
// GitHub will simply retry it on a later page view.
for (const url of failed) console.log(`::warning::Could not pre-render ${url}`);
