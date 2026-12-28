// A number that can be drawn or compared: not NaN, Infinity, nor a number in a text
export const is_number = value => typeof value === 'number' && Number.isFinite(value);
// {...}: not null, nor a list
export const is_object = value => value !== null && typeof value === 'object' && !Array.isArray(value);
