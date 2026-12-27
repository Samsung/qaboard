import { describe, expect, it } from 'vitest';
import { provenance } from '../provenance';

const new_commit = { id: 'n000000000', branch: 'feature/denoise', authored_datetime: '2026-09-02T00:00:00Z' };
const head = { id: 'h000000000', branch: 'develop' };
const context = (commit, more) => ({ commit, new_commit, new_project: 'p', new_batch: 'default', new_filter: '', reference_branch: 'develop', latest: commit?.id === head.id, ...more });

describe('provenance', () => {
  it('says milestones first', () => {
    expect(provenance({ milestone: {} }, context(head)).kind).toBe('milestone');
  });
  it('waits for the commit', () => {
    expect(provenance({}, context(undefined)).kind).toBe('loading');
  });
  it('knows the latest commit of the reference branch', () => {
    expect(provenance({ batch: 'default' }, context(head))).toEqual({ kind: 'latest', branch: 'develop' });
  });
  it('knows older commits of the reference branch', () => {
    expect(provenance({}, context({ id: 'abcdef1234', branch: 'develop' }))).toEqual({ kind: 'behind', branch: 'develop' });
  });
  it('waits for the latest commit of the reference branch to tell if it is it', () => {
    expect(provenance({}, context({ id: 'abcdef1234', branch: 'develop' }, { latest: undefined }))).toEqual({ kind: 'loading' });
    expect(provenance({}, context({ id: 'abcdef1234', branch: 'develop' }, { latest: null })).kind).toBe('on-branch');
  });
  it('knows commits of the same branch as the new one, before or after it', () => {
    expect(provenance({}, context({ id: 'e000000000', branch: 'feature/denoise', authored_datetime: '2026-09-01T00:00:00Z' })).kind).toBe('earlier');
    expect(provenance({}, context({ id: 'e000000000', branch: 'feature/denoise', authored_datetime: '2026-09-03T00:00:00Z' })).kind).toBe('later');
  });
  it("knows an experiment's previous runs, whoever ran them", () => {
    const old = { id: 'e000000000', branch: 'feature/denoise', authored_datetime: '2026-09-01T00:00:00Z' };
    const kind = (batch, commit, more) => provenance({ batch }, context(commit, { new_batch: '@alice| loss/focal', ...more })).kind;
    expect(kind('@bob| loss/focal', old)).toBe('experiment');
    expect(kind('@bob| loss/focal', { ...old, branch: 'develop' })).toBe('experiment');
    // another experiment, later runs, the reference branch's latest
    expect(kind('@bob| loss', old)).toBe('earlier');
    expect(kind('@bob| loss/focal', { ...old, authored_datetime: '2026-09-03T00:00:00Z' })).toBe('later');
    expect(kind('@bob| loss/focal', head)).toBe('latest');
    expect(kind('@bob| loss/focal', { ...old, branch: 'develop' }, { latest: undefined })).toBe('loading');
    // the CI's results aren't an experiment
    expect(kind('default', old, { new_batch: 'default' })).toBe('earlier');
  });
  it('says commits could not load', () => {
    expect(provenance({ error: '404 Not Found', commit_id: 'abcdef1234' }, context(undefined))).toEqual({ kind: 'error' });
  });
  it('the same commit in another project is not the same runs', () => {
    expect(provenance({ project: 'other', batch: 'default' }, context(new_commit)).kind).toBe('commit');
  });
  it('knows the new commit with another batch', () => {
    expect(provenance({ batch: 'nightly' }, context(new_commit))).toEqual({ kind: 'same-commit' });
    expect(provenance({ batch: 'default' }, context(new_commit)).kind).toBe('same-runs');
  });
  it("knows the same runs when the commit shows its only batch, whatever was asked for", () => {
    // e.g. local runs, "@alice| default", compared with the default reference: the same commit, its only batch
    const commit = { ...new_commit, batches: { '@alice| default': {} } };
    expect(provenance({ batch: 'default' }, context(commit, { new_batch: '@alice| default' })).kind).toBe('same-runs');
    const two = { ...new_commit, batches: { '@alice| default': {}, default: {} } };
    expect(provenance({ batch: 'default' }, context(two, { new_batch: '@alice| default' })).kind).toBe('same-commit');
  });
  it('falls back to the commit', () => {
    expect(provenance({}, context({ id: 'c000000000', branch: 'other' })).kind).toBe('commit');
  });
});
