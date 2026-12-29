// Saving an export's files as a collection (docs/design/export-to-collection.md): the server registers each copied
// file as an input, with a lineage edge to its run, and saves the collection. Copies only: links are the runs' own
// files, which break when runs are cleaned up.

// The notes of version 1, prefilled: where the files come from. Users edit them; the server writes the same when
// they're empty (backend/export_collections.py `provenance`)
export const export_provenance = ({ project, commit, batch, filter, files, nb_crops = 0, nb_files }) => {
  const parts = [`Exported from ${project}`];
  if (commit) parts.push(`commit ${String(commit).slice(0, 8)}`);
  if (batch) parts.push(`batch ${batch}`);
  if (filter) parts.push(`filter "${filter}"`);
  let text = `${parts.join(', ')}: ${files}`;
  if (nb_crops > 0) text += ` with crops of regions (${nb_crops})`;
  if (typeof nb_files === 'number') text += `. ${nb_files.toLocaleString('en-US')} file${nb_files === 1 ? '' : 's'}`;
  return `${text}.`;
};

// What the request sends, from the dialog's fields. `notes` null: the prefilled provenance
export const collection_request = ({ name, description, notes, provenance, visibility }) => ({
  name: String(name ?? '').trim(),
  ...(description?.trim() ? { description: description.trim() } : {}),
  notes: (notes ?? provenance ?? '').trim(),
  shared: visibility === 'shared',
});

// What the preview's collection_check says, for the dialog: null when the collection can be saved
export const collection_problem = check => check?.error ? { reason: check.reason, message: check.error } : null;
