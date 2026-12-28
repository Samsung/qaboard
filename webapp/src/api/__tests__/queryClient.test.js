// What browsers keep between visits, so that pages show at once (queryClient.js)
import { QueryClient } from '@tanstack/react-query';

import { anyBatchQuery, batchesPagesQuery, projectQuery } from '../queries';
import { persistOptions } from '../queryClient';

const { shouldDehydrateQuery } = persistOptions.dehydrateOptions;
const day = 24 * 3600 * 1000;
const project = 'group/repo';
const page = batches => ({ pages: [{ batches, has_more: false }], pageParams: [0] });

const is_kept = ({ queryKey }, data, updatedAt = Date.now()) => {
  const client = new QueryClient();
  client.setQueryData(queryKey, data, { updatedAt });
  return shouldDehydrateQuery(client.getQueryCache().find({ queryKey }));
};

test('that people ran something in the projects used recently: lists of commits wait for it', () => {
  for (const query of [anyBatchQuery({ project, origin: 'webapp,local' }), anyBatchQuery({ project, scope: 'mine', viewer: 1 })]) {
    expect(is_kept(query, page([{ id: 1 }]))).toBe(true);
    expect(is_kept(query, page([{ id: 1 }]), Date.now() - 4 * day)).toBe(false);
    // it changes as soon as they run something: we ask again
    expect(is_kept(query, page([]))).toBe(false);
  }
});

test('the projects used recently, not lists of batches', () => {
  expect(is_kept(projectQuery(project), { id: project })).toBe(true);
  expect(is_kept(projectQuery(project), { id: project }, Date.now() - 4 * day)).toBe(false);
  expect(is_kept(batchesPagesQuery({ project }), page([{ id: 1 }]))).toBe(false);
});
