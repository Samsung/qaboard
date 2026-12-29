// @ts-check
// Public ids (backend/public_ids.py, docs/design/public-ids.md): links and API calls name runs, batches, milestones,
// collections, inputs, users, groups, tokens, jobs... by their public id rather than by their integer id, which tells
// how many the server has. The server takes both: rows from before public ids, and older servers, only have `id`.
/** @typedef {{ id?: number | string, public_id?: string | null }} Row */
/** @type {(row: Row | null | undefined) => number | string | undefined} */
export const ref = row => row?.public_id ?? row?.id;

// What pages' URLs take: an integer id or a public id (16 characters of a-z and 2-7, never only digits)
export const REF_PATTERN = '\\d+|[a-z2-7]{16}';
const REF = new RegExp(`^(?:${REF_PATTERN})$`);
/**
 * @param {unknown} value
 * @returns {value is number | string}
 */
export const is_ref = value => typeof value === 'number' ? Number.isInteger(value) && value >= 0 : typeof value === 'string' && REF.test(value);
// A ref read from a URL: integer ids as numbers, like the answers' `id`
/** @type {(value: string | null | undefined) => number | string | null} */
export const parse_ref = value => /^\d+$/.test(value ?? '') ? Number(value) : (is_ref(value) ? value : null);
// Whether `row` is the one `value` (an integer or public id, e.g. from a URL) names
/** @type {(row: Row | null | undefined, value: number | string | null | undefined) => boolean} */
export const is_named = (row, value) => value !== null && value !== undefined && row != null && (row.id === value || (row.public_id != null && row.public_id === value) || String(row.id) === String(value));
