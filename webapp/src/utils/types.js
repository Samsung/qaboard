// @ts-check
// A number that can be drawn or compared: not NaN, Infinity, nor a number in a text
/** @param {unknown} value @returns {value is number} */
export const is_number = value => typeof value === 'number' && Number.isFinite(value);
// {...}: not null, nor a list
/** @param {unknown} value @returns {value is Record<string, any>} */
export const is_object = value => value !== null && typeof value === 'object' && !Array.isArray(value);
