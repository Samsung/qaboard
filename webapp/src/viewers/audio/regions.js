// Regions of a sound: { start, end } in seconds, with a label for the presets

const isTime = value => typeof value === 'number' && Number.isFinite(value) && value >= 0;
export const isRegion = region => isTime(region?.start) && isTime(region?.end) && region.end > region.start;

// The part of a region that is in a sound of this duration, or null
export const regionIn = (region, duration) => {
  if (!isRegion(region) || region.start >= duration) return null;
  return { start: region.start, end: Math.min(region.end, duration) };
};

export const sameRegion = (a, b) => !!a && !!b && a.start === b.start && a.end === b.end;

// The region after (by: 1) or before (-1) the one selected, around the ends. Without one: the first, or the last
export const stepRegion = (regions, selected, by) => {
  if (regions.length === 0) return null;
  const index = regions.findIndex(region => sameRegion(region, selected));
  if (index === -1) return regions.at(by > 0 ? 0 : -1);
  return regions.at((index + by) % regions.length);
};
