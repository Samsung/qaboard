/**
 * Which viewer the app of `qa mcp` opens for a file, from what the server's `read_output` answers
 * (output_content in qaboard/evidence/answers.py). Run with: cd webapp && npm test -- mcp-app
 */
import fs from 'node:fs';
import path from 'node:path';
import { render } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import { Content } from '../outputs';

const fixture = name => fs.readFileSync(path.join(import.meta.dirname, '../../../../tests/fixtures', name), 'utf8');
const data = (file, kind, extra = {}) => ({ view: 'content', run_id: 2, reference_run_id: 12, path: file, kind, declared: null, new: '', reference: null, ...extra });
// whether the file's view has this element
const shows = (content, selector) => {
  const { container, unmount } = render(<Content data={content}/>);
  const found = container.querySelector(selector) !== null;
  unmount();
  return found;
};

describe('Content', () => {
  it('opens the web app\'s viewers', () => {
    const benchmarks = fixture('benchmarks/kitefin.benchmarks.json');
    expect(shows(data('kitefin.benchmarks.json', 'benchmarks', { new: benchmarks, reference: benchmarks }), '.qa-bench')).toBe(true);
    expect(shows(data('timings.txt', 'benchmarks', { declared: 'benchmarks/go', new: fixture('benchmarks/go-bench.txt') }), '.qa-bench')).toBe(true);
    const junit = fixture('junit/junit.xml');
    expect(shows(data('junit.xml', 'junit', { new: junit, reference: junit }), '.qa-junit')).toBe(true);
    expect(shows(data('cpu.folded', 'flame', { new: fixture('flamegraphs/py-spy.folded') }), '.qa-flame-graph')).toBe(true);
  });

  it('opens conversations by their type in qaboard.yaml, or their name', () => {
    const transcript = { new: fixture('transcripts/inspect-new.json'), reference: fixture('transcripts/inspect-reference.json') };
    expect(shows(data('logs/eval.json', 'other', { declared: 'transcript', ...transcript }), '.qa-transcript')).toBe(true);
    expect(shows(data('agent.transcript.json', 'text', transcript), '.qa-transcript')).toBe(true);
  });

  it('shows the rest as text, and files named like a format that aren\'t in it', () => {
    expect(shows(data('detections.json', 'text', { new: '{"boxes": 3}', reference: '{"boxes": 2}' }), '.qa-text tr.qa-text-added')).toBe(true);
    expect(shows(data('kitefin.benchmarks.json', 'benchmarks', { new: 'not benchmarks' }), '.qa-text')).toBe(true);
    expect(shows(data('agent.transcript.json', 'text', { new: '{"not": "a conversation"}' }), '.qa-text')).toBe(true);
  });

  it('shows results of shapes it doesn\'t expect as text', () => {
    expect(shows(data({ a: 1 }, 'text', { new: { not: 'text' }, reference: 12, declared: ['x'] }), '.qa-text')).toBe(true);
  });
});
