// A commit's artifacts, as `qa save-artifacts` saved them (artifactsQuery: GET /api/v1/commit/<id>/artifacts/groups):
// which groups they belong to, and how they compare with the reference's. Shared by the Artifacts view
// (ArtifactsView.jsx) and the line of Run tests / tuning (ArtifactsLine.jsx), so that they give the same numbers.
import { compare_data } from "../utils";

// What they are, the same words everywhere (docs: website/docs/storage/artifacts.mdx)
export const artifacts_definition = "the files QA-Board needs to run this commit again: build, models, scripts";

// The groups `qa save-artifacts` adds to those of qaboard.yaml (save_artifacts in qaboard/qa.py): one for people
const added_by_qa = ['__qaboard.yaml', '__qatools', '__sub-qaboard.yaml', '__metrics.yaml', '__batches.yaml', '__envrc'];
export const always_saved = '__qaboard';

// The group people see for one of the manifests'
const group_id = group => added_by_qa.includes(group) ? always_saved : group;
export const group_label = id => id === always_saved ? 'always saved' : id.replace(/^__/, '');

const in_group = (file, id) => (file.groups ?? []).some(group => group_id(group) === id);

// The groups to choose from: those of qaboard.yaml first (also those that matched no file: it's what people look for
// when a run misses one), then those of `qa save-artifacts --file`, then qa's own. [{ id, label, count }]
export const artifact_groups = (artifacts, config) => {
  const files = Object.values(artifacts?.files ?? {});
  const saved = [...new Set((artifacts?.groups ?? []).map(group_id))];
  const declared = Object.keys(config?.artifacts ?? {});
  const others = saved.filter(id => !declared.includes(id) && id !== always_saved);
  return [...declared, ...others, ...(saved.includes(always_saved) ? [always_saved] : [])]
    .map(id => ({ id, label: group_label(id), count: files.filter(file => in_group(file, id)).length }));
};

// The files of a group (all of them without one), without those that are in git when asked: { path: {st_size...} }
export const select_files = (artifacts, { group, hide_in_git = false } = {}) => Object.fromEntries(
  Object.entries(artifacts?.files ?? {}).filter(([, file]) => (!group || in_group(file, group)) && !(hide_in_git && file.in_git === true))
);

export const total_size = files => Object.values(files).reduce((total, file) => total + (file.st_size ?? 0), 0);

// Older versions of `qa` don't say which files are in git
export const says_in_git = files => Object.values(files).some(file => file.in_git !== undefined);

// How the files compare with the reference's. differ: changed, added or removed; unknown: their hashes can't be compared
export const compare_files = (files, reference) => {
  const paths = new Set([...Object.keys(files), ...Object.keys(reference)]);
  let differ = 0, unknown = 0;
  for (const path of paths) {
    const comparison = files[path] && reference[path] ? compare_data(path, files[path], reference[path]) : 'different';
    if (comparison === 'different') differ += 1;
    if (comparison === 'unknown') unknown += 1;
  }
  return { differ, unknown };
};

export const comparison_text = ({ differ, unknown }) => [
  differ > 0 ? `${differ.toLocaleString('en')} differ${differ === 1 ? 's' : ''} from the reference` : unknown > 0 ? undefined : 'same as the reference',
  unknown > 0 ? `${unknown.toLocaleString('en')} can't be compared` : undefined,
].filter(Boolean).join(', ');

export const files_text = count => `${count.toLocaleString('en')} file${count === 1 ? '' : 's'}`;
