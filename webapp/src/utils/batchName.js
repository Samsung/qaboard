// @ts-check
// What batches are called
// A user's local batches are "@user| label": "user 🏠 label", or "user 🏠" for their default one
/** @import { AnyBatch } from "../api/types" */
/** @typedef {Partial<Pick<AnyBatch, "label" | "data">>} Named  what we need of a batch to call it */

/** @type {(batch: Named & { label: string }) => string | null} */
export const local_batch_user = batch => (batch.data || {}).type === 'local' || !!batch.label.match(/^@.+\| .+/)
  ? batch.label.replace('@', '').split('| ')[0]
  : null;
// What a batch is called wherever the UI shows it. The CI's batch is labeled "default": the UI calls it "default" too,
// never "CI batch" (a small CI tag next to it can say that the CI ran it). Local batches are "@alice| name": "name",
// "local run" for their default one, or with `with_user`, "alice 🏠 name" ("alice 🏠" for their default one).
/** @type {(batch?: Named | null, options?: { with_user?: boolean }) => string} */
export const batch_name = (batch, { with_user = false } = {}) => {
  const label = batch?.label ?? 'default';
  if (with_user) {
    const user = local_batch_user({ ...batch, label });
    if (user !== null) {
      const own = label.replace('@', '').split('| ')[1];
      return own && own !== 'default' ? `${user} 🏠 ${own}` : `${user} 🏠`;
    }
    return label;
  }
  const local = label.match(/^@[^|]+\| (.*)$/);
  if (local) return local[1] === 'default' ? 'local run' : local[1];
  return label;
};
// with the user of local batches
/** @type {(batch?: Named | null) => string} */
export const pretty_label = batch => batch_name(batch, { with_user: true })
