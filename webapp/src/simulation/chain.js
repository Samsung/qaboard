// What the simulation of a run shows of its pipeline: the blocks in the order they run, the streams they read and
// write, and each block's parameters. From what the project's params(context) answers for the run's configuration
// (qaboard/params_contract.py), as components/tuning/params.js reads it.

const starts_with = (path, prefix) => prefix.length <= path.length && prefix.every((part, i) => path[i] === part);

// Where a parameter belongs: what the project says, else its key's parts: "denoise.strength" => ["denoise"]
const path_of = param => param.path?.length ? param.path : param.key.split('.').slice(0, -1);
const id_of = path => path.join('/');

/** The name to show: the project's, else the key without its block: "denoise.strength" => "strength" */
export const param_label = param => param.label ?? param.key.split('.').pop();

/**
 * {blocks: [{id, path, name, inputs, outputs, enabled, sections: [{name, params}]}], flags: [param], has_streams}.
 * `inputs` and `outputs` are null when the project doesn't say. Without `blocks`, they come from the parameters' paths,
 * in the order they're described. Parameters of no listed block get their own, at the end.
 */
export const chain_from = (described_blocks, params) => {
  const all = [...params];
  const flags = all.filter(p => p.flag && p.type === 'Bool');
  const blocks = (described_blocks ?? []).map(b => ({
    path: b.path, inputs: b.inputs ?? null, outputs: b.outputs ?? null, enabled: b.enabled !== false, params: [],
  }));
  // the longest path first: ["FE", "START_0"] before ["FE"]
  const block_of = path => blocks.reduce((best, b) => starts_with(path, b.path) && b.path.length > (best?.path.length ?? 0) ? b : best, null);
  for (const param of all) {
    if (flags.includes(param)) continue;
    const path = path_of(param);
    let block = block_of(path);
    if (!block) {
      block = { path: path.length ? path : ['parameters'], inputs: null, outputs: null, enabled: true, params: [] };
      blocks.push(block);
    }
    block.params.push([path.slice(block.path.length).join(' / '), param]);
  }
  return {
    flags,
    has_streams: blocks.some(b => b.inputs || b.outputs),
    blocks: blocks.map(({ params: own, ...block }) => {
      const sections = new Map();
      for (const [name, param] of own) sections.set(name, [...(sections.get(name) ?? []), param]);
      return { ...block, id: id_of(block.path), name: block.path.at(-1), sections: [...sections].map(([name, params]) => ({ name, params })) };
    }),
  };
};

/**
 * The list's rows: the blocks, with a title before those of a group ("FE" for ["FE", "START_0"]).
 * [{group, depth, id} | {block, index, depth}]
 */
export const rows_from = blocks => {
  const rows = [];
  let previous = [];
  blocks.forEach((block, index) => {
    const groups = block.path.slice(0, -1);
    groups.forEach((group, depth) => {
      const path = groups.slice(0, depth + 1);
      if (!starts_with(previous, path)) rows.push({ group, depth, id: `${id_of(path)}#${index}` });
    });
    previous = groups;
    rows.push({ block, index, depth: groups.length });
  });
  return rows;
};

/**
 * The block that makes what `blocks[index]` reads: the nearest one before it that is enabled and writes a stream with
 * that name. Its index, or -1: nothing makes it.
 */
export const source_of = (blocks, index, stream) => {
  for (let i = index - 1; i >= 0; i--)
    if (blocks[i].enabled && blocks[i].outputs?.some(output => output.name === stream)) return i;
  return -1;
};

/**
 * What the block selected is connected to:
 * {feeds: Map(index => Set of stream names it gives to the block), missing: Set (inputs nothing makes), used: Set (its
 * outputs that later blocks read)}
 */
export const connections = (blocks, selected) => {
  const feeds = new Map();
  const missing = new Set();
  const used = new Set();
  for (const { name } of blocks[selected]?.inputs ?? []) {
    const source = source_of(blocks, selected, name);
    if (source < 0) missing.add(name);
    else feeds.set(source, new Set([...(feeds.get(source) ?? []), name]));
  }
  if (blocks[selected]?.enabled) blocks.forEach((block, index) => {
    if (index <= selected) return;
    for (const { name } of block.inputs ?? []) if (source_of(blocks, index, name) === selected) used.add(name);
  });
  return { feeds, missing, used };
};

/** Where the run saved what the block reads: its own `file` for the input, else its source's for that output */
export const input_streams = (blocks, index) => (blocks[index]?.inputs ?? []).map(input => {
  const source = blocks[source_of(blocks, index, input.name)];
  return { ...input, from: source?.name ?? null, file: input.file ?? source?.outputs.find(output => output.name === input.name)?.file ?? null };
});
