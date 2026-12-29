// Whether batches started (or runs redone) from the web app can run, and what it says: batches/batchSituation.js
import { situation_of, server_problem, blocked_summary, remedies, repos_pattern, ref_matches } from '../batchSituation';

const config = (start, redo = start) => ({ batches: { start, redo }, server_actions: { batches: !start || !redo } });
const agents = (list, extra = {}) => ({ enabled: true, exclusive: true, agents: list, loading: false, ...extra });
const none = agents([]);
const runner = { name: 'runner', online: true, refs: null };
const offline = { name: 'runner', online: false, refs: null };

describe('situation_of', () => {
  it('lets the server run what it starts itself', () => {
    const situation = situation_of({ config: config(null), agents: agents([], { exclusive: false }) });
    expect(situation).toMatchObject({ who: 'server', blocked: false });
    expect(blocked_summary(situation)).toBeNull();
    expect(remedies(situation)).toEqual([]);
  });

  it("blocks where the server starts no batches and no agent runs the project's", () => {
    const situation = situation_of({ config: config('no_runner'), agents: none });
    expect(situation).toMatchObject({ who: 'none', blocked: true, reason: 'no_runner' });
    expect(blocked_summary(situation)).toBe("This QA-Board server doesn't start batches itself, and no agent runs this project's.");
    expect(remedies(situation)).toEqual(['agent', 'terminal', 'admins']);
    expect(blocked_summary(situation_of({ config: config('no_runner'), agents: none, redo: true }))).toMatch(/doesn't redo runs itself/);
  });

  it("doesn't count agents that only write exports", () => {
    const exporter = { ...runner, name: 'exporter', batches: false, export_roots: ['results'] };
    expect(situation_of({ config: config('no_runner'), agents: agents([exporter]) })).toMatchObject({ who: 'none', blocked: true, reason: 'no_runner' });
    expect(situation_of({ config: config('no_runner'), agents: agents([exporter, runner]) })).toMatchObject({ who: 'agent', agents: ['runner'] });
  });

  it('follows servers from before `batches`', () => {
    expect(server_problem({ server_actions: { batches: false } })).toBe('no_runner');
    expect(server_problem({ server_actions: { batches: true } })).toBeNull();
    expect(server_problem({})).toBeNull();
    expect(situation_of({ config: { server_actions: { batches: false } }, agents: { agents: [] } }).blocked).toBe(true);
  });

  it('redoes runs through the LSF bridge, when the server starts no batches', () => {
    expect(situation_of({ config: config('no_runner', null), agents: none, redo: true })).toMatchObject({ who: 'server', blocked: false });
    expect(situation_of({ config: config('no_runner', null), agents: none })).toMatchObject({ blocked: true, reason: 'no_runner' });
    // with LSF and no bridge: batches start, runs aren't redone
    const lsf = config(null, 'no_lsf_bridge');
    expect(situation_of({ config: lsf, agents: agents([], { exclusive: false }) }).blocked).toBe(false);
    const redo = situation_of({ config: lsf, agents: agents([], { exclusive: false }), redo: true });
    expect(redo).toMatchObject({ blocked: true, reason: 'no_lsf_bridge' });
    expect(remedies(redo)).toEqual(['terminal', 'admins']);
  });

  it('blocks everything with a runner the server doesn\'t know', () => {
    const situation = situation_of({ config: config('unknown_runner'), agents: agents([], { exclusive: false }) });
    expect(situation).toMatchObject({ blocked: true, reason: 'unknown_runner' });
    expect(blocked_summary(situation)).toMatch(/isn't valid/);
  });

  it('lets the agents that run run it, and says when they may refuse the branch', () => {
    const situation = situation_of({ config: config('no_runner'), agents: agents([runner, { name: 'other', online: false }]), branch: 'main', default_branch: 'main' });
    expect(situation).toMatchObject({ who: 'agent', blocked: false, agents: ['runner'], branch_note: null });
    // by default an agent runs the default branch
    expect(situation_of({ config: config('no_runner'), agents: agents([runner]), branch: 'feature', default_branch: 'main' }).branch_note)
      .toEqual({ branch: 'feature', refs: ['main'] });
    expect(situation_of({ config: config('no_runner'), agents: agents([{ ...runner, refs: ['release/*'] }]), branch: 'release/2.0', default_branch: 'main' }).branch_note).toBeNull();
    expect(situation_of({ config: config('no_runner'), agents: agents([{ ...runner, refs: ['*'] }]), branch: 'feature' }).branch_note).toBeNull();
    // without the default branch, we can't tell
    expect(situation_of({ config: config('no_runner'), agents: agents([runner]), branch: 'feature' }).branch_note).toBeNull();
  });

  it('waits for the CI job QA-Board starts when no agent runs', () => {
    expect(situation_of({ config: config('no_runner'), agents: agents([offline], { dispatch: { label: 'qaboard-agent.yml of acme/app' } }) }))
      .toMatchObject({ who: 'ci', blocked: false });
  });

  it('blocks until an agent runs, and says which', () => {
    const situation = situation_of({ config: config('no_runner'), agents: agents([offline]) });
    expect(situation).toMatchObject({ blocked: true, reason: 'agents_offline', agents: ['runner'] });
    expect(blocked_summary(situation)).toBe("The project's agents run its batches, and none is running now (runner).");
    expect(remedies(situation)).toEqual(['agent', 'terminal']);
    // redo too
    expect(situation_of({ config: config('no_runner'), agents: agents([offline]), redo: true }).reason).toBe('agents_offline');
    const expired = situation_of({ config: config('no_runner'), agents: agents([{ ...offline, expired: true }]) });
    expect(expired).toMatchObject({ blocked: true, reason: 'agents_expired' });
    expect(blocked_summary(expired)).toBe("The token of the project's agent expired (runner).");
  });

  it('follows the agent people choose, where the server runs batches too', () => {
    const both = agents([{ name: 'korea', online: true }, { name: 'india', online: false }], { exclusive: false });
    expect(situation_of({ config: config(null), agents: both })).toMatchObject({ who: 'server' });
    expect(situation_of({ config: config(null), agents: both, run_on: 'agent:korea' })).toMatchObject({ who: 'agent', agents: ['korea'] });
    const india = situation_of({ config: config(null), agents: both, run_on: 'agent:india' });
    expect(india).toMatchObject({ blocked: true, reason: 'agent_offline', agent: 'india' });
    expect(blocked_summary(india)).toBe("The agent india isn't running.");
    expect(remedies(india)).toContain('other_agent');
    expect(situation_of({ config: config(null), agents: both, run_on: 'agent:mars' })).toMatchObject({ blocked: true, reason: 'unknown_agent' });
    expect(situation_of({ config: config(null), agents: agents([], { exclusive: false }), run_on: 'agent' })).toMatchObject({ blocked: true, reason: 'no_agent' });
    // a server runner that is broken doesn't matter to an agent
    expect(situation_of({ config: config('unknown_runner'), agents: both, run_on: 'agent' })).toMatchObject({ who: 'agent', blocked: false });
  });

  it("doesn't block while the agents load", () => {
    expect(situation_of({ config: config('no_runner'), agents: { agents: [], loading: true } })).toMatchObject({ who: 'unknown', blocked: false });
  });
});

describe('helpers', () => {
  it('matches branches like the agent', () => {
    expect(ref_matches('release/1.2', 'release/*')).toBe(true);
    expect(ref_matches('main', 'release/*')).toBe(false);
    expect(ref_matches('v1x2', 'v1.2')).toBe(false);
  });

  it("gives the agent's --repos for the project's repository", () => {
    expect(repos_pattern('https://github.com/acme/app')).toBe('github.com/acme/app');
    expect(repos_pattern('https://GitLab.example.com/acme/camera/app.git/')).toBe('gitlab.example.com/acme/camera/app');
    expect(repos_pattern(undefined)).toBeNull();
    expect(repos_pattern('https://github.com')).toBeNull();
  });
});
