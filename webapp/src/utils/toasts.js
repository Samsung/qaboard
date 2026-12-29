import { Intent } from "@blueprintjs/core";

import { errorMessage } from "../api/http";
import { toaster } from "../toaster";

// How an action ended
export const showSuccess = message => toaster.show({ message, intent: Intent.SUCCESS, icon: 'tick', timeout: 3000 });
export const showError = error => toaster.show({ message: errorMessage(error), intent: Intent.DANGER, timeout: 8000 });
