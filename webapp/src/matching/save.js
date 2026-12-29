// @ts-check
// Saving the rules in the URL (src/matching/rules.js), with a toast to undo: a rule changes the references of many runs
import { Intent } from "@blueprintjs/core";

import { updateSelected } from "../routing/selection";
import { toaster } from "../toaster";
import { rules_defaults, rules_to_selection } from "./rules";

/** @import { ReferenceRules } from "../api/types" */

/** @type {(rules: ReferenceRules) => void} */
const save = rules => updateSelected(rules_to_selection(rules), { defaults: rules_defaults });

// `message`: what changed, shown with Undo. Without, nothing is shown.
/** @type {(previous: ReferenceRules, next: ReferenceRules, message?: string) => void} */
export const save_rules = (previous, next, message) => {
  save(next);
  if (message) toaster.show({
    message,
    icon: 'link',
    intent: Intent.NONE,
    timeout: 8000,
    action: { text: 'Undo', onClick: () => save(previous) },
  }, 'reference-rules');
};
