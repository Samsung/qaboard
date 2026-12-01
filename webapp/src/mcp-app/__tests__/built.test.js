/**
 * The app of `qa mcp` is committed built (qaboard/mcp_app.html): pip installs of the repository and the backend's
 * image have no npm. It says what it was built from: this fails when its sources changed since.
 * Fix with: cd webapp && npm run build:mcp-app
 * Run with: cd webapp && npm test -- mcp-app
 */
import { createHash } from 'node:crypto';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { cwd } from 'node:process';
import { describe, expect, it } from 'vitest';

// vitest runs in webapp/
const html = readFileSync(resolve(cwd(), '../qaboard/mcp_app.html'), 'utf-8');
const sources = JSON.parse(html.match(/<script type="application\/json" id="sources">(.*?)<\/script>/s)[1]);

describe('qaboard/mcp_app.html', () => {
  it('is built from the sources as they are (else: npm run build:mcp-app)', () => {
    const hash = createHash('sha256');
    for (const file of sources.files) hash.update(file).update('\0').update(readFileSync(resolve(cwd(), file))).update('\0');
    expect(hash.digest('hex')).toBe(sources.hash);
  });

  // The app is its own files and standalone viewers: what imports the web app (its API, its pages) doesn't belong
  // in a page that runs in a chat, and would bring megabytes
  it('has only the app and the standalone viewers', () => {
    expect(sources.files.length).toBeGreaterThan(20);
    const allowed = /^src\/(mcp-app|viewers\/(benchmarks|flamegraph|junit|transcript))\/[\w.-]+$|^src\/viewers\/fileTypes\.js$/;
    expect(sources.files.filter(file => !allowed.test(file))).toEqual([]);
    // the JUnit viewer's adapter is the web app's
    expect(sources.files).not.toContain('src/viewers/junit/JunitViewer.jsx');
  });

  it('is one file: MCP hosts give it no network, QA-Board runs without internet access', () => {
    expect(html).not.toMatch(/<script[^>]+src=|<link[^>]+href=/);
    expect(html).not.toMatch(/@import|url\(\s*["']?https?:/);
    // a few MB at most: hosts load it for every answer it shows
    expect(html.length).toBeLessThan(2_000_000);
  });
});
