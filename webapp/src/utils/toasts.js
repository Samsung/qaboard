// @ts-check
import { Intent } from "@blueprintjs/core";

import { errorMessage } from "../api/http";
import { toaster } from "../toaster";

// How an action ended
/** @type {(message: string) => void} */
export const showSuccess = message => toaster.show({ message, intent: Intent.SUCCESS, icon: 'tick', timeout: 3000 });
/** @type {(error: Parameters<typeof errorMessage>[0]) => void} */
export const showError = error => toaster.show({ message: errorMessage(error), intent: Intent.DANGER, timeout: 8000 });
