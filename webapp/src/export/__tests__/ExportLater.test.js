import { describe, expect, it } from 'vitest';

import { exportQuery } from '../ExportLater';

describe('exportQuery', () => {
  const interval = (status, data) => exportQuery('abc').refetchInterval({ state: { status, data } });

  it('follows an export until it is done or failed', () => {
    expect(interval('success', { state: 'queued' })).toBe(2000);
    expect(interval('success', { state: 'running' })).toBe(2000);
    expect(interval('success', { state: 'done' })).toBe(false);
    expect(interval('success', { state: 'failed' })).toBe(false);
  });

  // deleted meanwhile (410), or no longer theirs (404): the last state it had doesn't keep it polling
  it('stops when the export is gone', () => {
    expect(interval('error', { state: 'running' })).toBe(false);
  });
});
