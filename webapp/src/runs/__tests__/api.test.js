/**
 * What the Runs page asks: the order, runs by their id, deletions by a few at a time.
 */
import { delete_runs, experiment_params, filter_params, runsByIdQuery, runsPagesQuery, runs_of } from '../api';
import { runs_state } from '../state';
import { http } from '../../api/http';

vi.mock('../../api/http', () => ({ http: { get: vi.fn(), post: vi.fn() } }));
beforeEach(() => { http.get.mockReset(); http.post.mockReset(); });

const project = 'kitefin/detector';
const params_of = search => runsPagesQuery({ project, experiment: 'a', state: runs_state(search) }).queryKey[1];

describe('the list', () => {
  it('asks the server for the order it knows, not for the others', () => {
    expect(params_of('?sort=-metrics.val/mAP').sort).toBe('-metrics.val/mAP');
    expect(params_of('?sort=duration').sort).toBe('duration');
    expect(params_of('?sort=params.lr').sort).toBeUndefined();
    expect(params_of('').sort).toBeUndefined();
  });

  it('has each run once, as pages move when runs start', () => {
    const pages = [{ runs: [{ id: 'a' }, { id: 'b' }] }, { runs: [{ id: 'b' }, { id: 'c' }] }];
    expect(runs_of({ pages }).map(run => run.id)).toEqual(['a', 'b', 'c']);
  });

  it('finds runs by id, whatever servers from before that answer', async () => {
    http.get.mockResolvedValue({ data: [{ id: 1, public_id: 'abcdefghijklmnop' }, { id: 2, public_id: 'bbcdefghijklmnop' }] });
    const query = runsByIdQuery({ project, ids: ['bbcdefghijklmnop'] });
    expect((await query.queryFn({})).map(run => run.id)).toEqual(['bbcdefghijklmnop']);
    expect(http.get.mock.calls[0][1].params).toMatchObject({ project, ids: 'bbcdefghijklmnop' });
  });

  it('finds as many runs as people ticked: the server takes 200 ids at once', async () => {
    http.get.mockImplementation(async (url, { params }) => ({ data: params.ids.split(',').map(id => ({ id: 1, public_id: id })) }));
    const ids = Array.from({ length: 450 }, (_, i) => `a${String(i).padStart(15, '0')}`);
    expect((await runsByIdQuery({ project, ids }).queryFn({})).map(run => run.id)).toEqual(ids);
    expect(http.get.mock.calls.map(call => call[1].params.ids.split(',').length)).toEqual([200, 200, 50]);
  });
});

describe('deleting', () => {
  it('selects what the page lists, or a whole experiment whatever the page filters', () => {
    const state = runs_state('?days=7&status=failed&q=lr&sort=duration&scope=mine');
    expect(filter_params({ project, experiment: 'a/b', state })).toEqual({ project, experiment: 'a/b', scope: 'mine', since_days: 7, origin: 'webapp,local', user: undefined, status: 'failed', q: 'lr' });
    expect(experiment_params({ project, experiment: 'a/b' })).toEqual({ project, experiment: 'a/b', since_days: 3650, origin: 'webapp,local' });
  });

  const ids = Array.from({ length: 60 }, (_, index) => `run${index}`);
  it('sends a few at a time, and says how far it is and what stays', async () => {
    http.post.mockImplementation(async (url, { ids }) => ({ data: { deleted: ids.filter(id => id !== 'run30'), kept: ids.filter(id => id === 'run30').map(id => ({ id, label: id, error: 'It runs' })), files_kept: 1 } }));
    const progress = [];
    const result = await delete_runs({ project, ids, soft: false, onProgress: done => progress.push(done) });
    expect(progress).toEqual([25, 50, 60]);
    expect(result.deleted).toHaveLength(59);
    expect(result).toMatchObject({ kept: [{ id: 'run30' }], files_kept: 3, error: null });
  });

  it('stops at an error, or when asked, and says what was deleted before', async () => {
    http.post.mockImplementationOnce(async (url, { ids }) => ({ data: { deleted: ids, kept: [] } })).mockRejectedValueOnce(new Error('away'));
    const failed = await delete_runs({ project, ids });
    expect([failed.deleted.length, failed.error.message, http.post.mock.calls.length]).toEqual([25, 'away', 2]);

    const controller = new AbortController();
    http.post.mockReset().mockImplementation(async (url, { ids }) => ({ data: { deleted: ids, kept: [] } }));
    const stopped = await delete_runs({ project, ids, signal: controller.signal, onProgress: () => controller.abort() });
    expect([stopped.deleted.length, stopped.error]).toEqual([25, null]);
  });
});
