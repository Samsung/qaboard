// @ts-check
// "1 run", "3 runs", "2 reference runs"
/** @type {(count: number, word: string, words?: string) => string} */
export const plural = (count, word, words = `${word}s`) => `${count} ${count === 1 ? word : words}`;
// The same for numbers that can be large: "12,345 runs"
/** @type {(count: number | null | undefined, word: string, words?: string) => string} */
export const plural_number = (count, word, words = `${word}s`) => `${(count ?? 0).toLocaleString('en')} ${count === 1 ? word : words}`;
