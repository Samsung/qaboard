// The rows of the hex view: 16 bytes each, of both files side by side. Rows aren't made in advance (a file can have millions):
// each part of the alignment says how many it has.
export const PER_ROW = 16;

/** { count, row(index) => { kind, first, second, length }, index_of(address, side) }. first, second: addresses, null when missing */
export const hex_rows = parts => {
  let count = 0;
  const groups = parts.map(part => {
    const lead = (part.first ?? part.second) % PER_ROW;
    const rows = Math.ceil((lead + part.length) / PER_ROW);
    const group = { ...part, lead, rows, start: count };
    count += rows;
    return group;
  });
  const row = index => {
    if (index < 0 || index >= count) return null;
    let low = 0, high = groups.length - 1;
    while (low < high) {
      const middle = (low + high + 1) >> 1;
      if (groups[middle].start <= index) low = middle; else high = middle - 1;
    }
    const { kind, first, second, lead, length, start } = groups[low];
    const from = Math.max(0, (index - start) * PER_ROW - lead);
    const to = Math.min(length, (index - start + 1) * PER_ROW - lead);
    return { kind, first: first === undefined ? null : first + from, second: second === undefined ? null : second + from, length: to - from, skip: index === start ? lead : 0 };
  };
  const index_of = (address, side = 'first') => {
    const group = groups.find(part => part[side] !== undefined && address >= part[side] && address < part[side] + part.length);
    if (!group) return address <= 0 ? 0 : Math.max(0, count - 1);
    return group.start + Math.floor((address - group[side] + group.lead) / PER_ROW);
  };
  return { count, row, index_of };
};
