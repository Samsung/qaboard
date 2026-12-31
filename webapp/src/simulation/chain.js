// What the simulation of a run shows of its pipeline: the blocks in the order they run, the streams they read and
// write, and each block's parameters. From what the project's params(context) answers for the run's configuration
// (qaboard/params_contract.py), as components/tuning/params.js reads it.

const starts_with = (path, prefix) => prefix.length <= path.length && prefix.every((part, i) => path[i] === part);

// Where a parameter belongs: what the project says, else its key's parts: "denoise.strength" => ["denoise"]
// (`group`: a name, or a list of them)
const path_of = param => param.group?.length ? [param.group].flat() : param.key.split('.').slice(0, -1);
const id_of = path => path.join('/');

/** The name to show: the project's, else the key without its block: "denoise.strength" => "strength" */
export const param_label = param => param.label ?? param.key.split('.').pop();

/**
 * {blocks: [{id, path, name, inputs, outputs, enabled, bypass, sections: [{name, params}]}], flags: [param], stop, has_streams}.
 * `bypass`: the key of the parameter that makes runs skip the block, `stop`: of the one that says after which block they
 * stop. Undefined when the project doesn't have them: the list then doesn't offer it.
 * `inputs` and `outputs` are null when the project doesn't say. Without `blocks`, they come from the parameters' groups,
 * in the order they're described. Parameters of no listed block get their own, at the end.
 */
export const chain_from = (described_blocks, params) => {
  const all = [...params];
  const flags = all.filter(p => p.flag && p.type === 'Bool');
  const stop = all.find(p => p.stop && p.type === 'String')?.key;
  const switches = new Set(all.filter(p => p.type === 'Bool' && !p.readonly).map(p => p.key));
  const blocks = (described_blocks ?? []).map(b => ({
    path: b.path, inputs: b.inputs ?? null, outputs: b.outputs ?? null, enabled: b.enabled !== false,
    bypass: switches.has(b.bypass) ? b.bypass : undefined, params: [],
  }));
  // what the list of blocks shows isn't repeated in their parameters
  const in_list = new Set([stop, ...blocks.map(b => b.bypass)]);
  // the longest path first: ["FE", "START_0"] before ["FE"]
  const block_of = path => blocks.reduce((best, b) => starts_with(path, b.path) && b.path.length > (best?.path.length ?? 0) ? b : best, null);
  for (const param of all) {
    if (flags.includes(param) || in_list.has(param.key)) continue;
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
    stop,
    has_streams: blocks.some(b => b.inputs || b.outputs),
    blocks: blocks.map(({ params: own, ...block }) => {
      const sections = new Map();
      for (const [name, param] of own) sections.set(name, [...(sections.get(name) ?? []), param]);
      return { ...block, id: id_of(block.path), name: block.path.at(-1), sections: [...sections].map(([name, params]) => ({ name, params })) };
    }),
  };
};

/**
 * The blocks as a run with these values does them: with `bypassed`, and `after_stop` for those after the block where it
 * stops. `values`: {key: value}
 */
export const blocks_of_run = ({ blocks, stop }, values) => {
  const last = blocks.findIndex(block => stop && block.id === values[stop]);
  return blocks.map((block, index) => ({
    ...block, bypassed: !!block.bypass && values[block.bypass] === true, stops: index === last, after_stop: last >= 0 && index > last,
  }));
};

/** A change of a run in words: "bypass denoise", "stop after sharpen". Others: null */
export const change_label = ({ blocks, stop }, key, value) => {
  if (key === stop) return value ? `stop after ${blocks.find(block => block.id === value)?.name ?? value}` : 'no stop';
  const block = blocks.find(block => block.bypass === key);
  return block ? `${value ? 'bypass' : 'no bypass of'} ${block.name}` : null;
};

/**
 * The list's rows: the blocks, and the sub-chains they're in ("FE" for ["FE", "START_0"]), each before its blocks.
 * [{group, id, depth, number, parents, members: [index], inputs, outputs} | {block, index, depth, number, parents}]
 * `number`: "2" for a sub-chain, "2.1" for its first block. `parents`: the ids of the sub-chains it's in.
 * A sub-chain's `inputs` are what it reads from the blocks before it, `outputs` what the blocks after it read, or without
 * any what its last block writes: [{name, type, index}], `index` being its block that reads or writes it.
 */
export const rows_from = blocks => {
  const rows = [];
  const counts = [];
  let open = [];
  const next_number = depth => {
    counts.length = depth + 1;
    counts[depth] = (counts[depth] ?? 0) + 1;
    return counts.join('.');
  };
  blocks.forEach((block, index) => {
    const groups = block.path.slice(0, -1);
    const kept = open.findIndex((row, depth) => row.group !== groups[depth]);
    if (kept >= 0) open = open.slice(0, kept);
    while (open.length < groups.length) {
      const depth = open.length;
      const row = { group: groups[depth], id: `${id_of(groups.slice(0, depth + 1))}#${index}`, depth, number: next_number(depth), parents: open.map(r => r.id), members: [] };
      rows.push(row);
      open = [...open, row];
    }
    for (const row of open) row.members.push(index);
    rows.push({ block, index, depth: groups.length, number: next_number(groups.length), parents: open.map(r => r.id) });
  });
  return rows.map(row => row.group ? { ...row, ...streams_of_group(blocks, row.members) } : row);
};

const streams_of_group = (blocks, members) => {
  const inside = new Set(members);
  const inputs = new Map();
  const outputs = new Map();
  blocks.forEach((block, index) => {
    for (const { name, type } of block.inputs ?? []) {
      const source = source_of(blocks, index, name);
      if (inside.has(index) && !inside.has(source) && !inputs.has(name)) inputs.set(name, { name, type, index });
      if (!inside.has(index) && inside.has(source)) outputs.set(name, { name, type: blocks[source].outputs.find(output => output.name === name).type, index: source });
    }
  });
  const last = members.at(-1);
  return { inputs: [...inputs.values()], outputs: outputs.size ? [...outputs.values()] : (blocks[last].outputs ?? []).map(({ name, type }) => ({ name, type, index: last })) };
};

/**
 * The block that makes what `blocks[index]` reads: the nearest one before it that is enabled and writes a stream with
 * that name. Without any, one that is bypassed: what it reads goes through it. Its index, or -1: nothing makes it.
 */
export const source_of = (blocks, index, stream) => {
  let through = -1;
  for (let i = index - 1; i >= 0; i--) {
    if (!blocks[i].enabled || !blocks[i].outputs?.some(output => output.name === stream)) continue;
    if (!blocks[i].bypassed) return i;
    if (through < 0) through = i;
  }
  return through;
};

/**
 * Where the block selected gets what it reads:
 * {feeds: Map(index => Set of stream names it gives to the block), missing: Set (inputs nothing makes)}
 */
export const connections = (blocks, selected) => {
  const feeds = new Map();
  const missing = new Set();
  for (const { name } of blocks[selected]?.inputs ?? []) {
    const source = source_of(blocks, selected, name);
    if (source < 0) missing.add(name);
    else feeds.set(source, new Set([...(feeds.get(source) ?? []), name]));
  }
  return { feeds, missing };
};

export const end_key = ({ index, side, name }) => `${index} ${side} ${name}`;
/**
 * The ends of a stream, from one of them: {index, side: 'in' | 'out', name}. An input's are itself and the output it
 * comes from, an output's are itself and the inputs that read it. A Set of end_key(), empty for an input nothing writes
 */
export const stream_ends = (blocks, end) => {
  const { index, side, name } = end;
  const others = [];
  if (side === 'in') {
    const source = source_of(blocks, index, name);
    if (source >= 0) others.push({ index: source, side: 'out', name });
  } else if (blocks[index]?.enabled) blocks.forEach((block, i) => {
    if (i > index && block.inputs?.some(input => input.name === name) && source_of(blocks, i, name) === index) others.push({ index: i, side: 'in', name });
  });
  return new Set(others.length || side === 'out' ? [end, ...others].map(end_key) : []);
};

const saved_by = block => {
  const stream = block.outputs?.find(output => output.file);
  return stream ? { name: stream.name, file: stream.file } : null;
};
/**
 * A run gives one image, whatever block people look at: {input, output: {name, file} or null, until}.
 * `output`: what the last block that ran saved, its first stream. `until`: that block's name when the run stopped before
 * the end. `input`: what the pipeline starts from: a file a block reads that no block writes, else what the first writes.
 * `blocks`: from blocks_of_run(), with the run's own values
 */
export const run_images = blocks => {
  const last = blocks.findLast(block => block.enabled && !block.bypassed && !block.after_stop && saved_by(block));
  const own = blocks.flatMap((block, index) => (block.inputs ?? []).filter(input => input.file && source_of(blocks, index, input.name) < 0))[0];
  const first = blocks.find(block => !block.inputs?.length && saved_by(block));
  return {
    input: own ? { name: own.name, file: own.file } : first ? saved_by(first) : null,
    output: last ? saved_by(last) : null,
    until: last && blocks.some(block => block.after_stop) ? last.name : null,
  };
};
