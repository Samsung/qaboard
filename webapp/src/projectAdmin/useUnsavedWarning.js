import { useEffect } from "react";

// Warns before closing or reloading the page with changes that weren't saved, like the tuning page's editor
export const useUnsavedWarning = changed => {
  useEffect(() => {
    if (!changed) return;
    const onBeforeUnload = e => { e.preventDefault(); e.returnValue = ""; };
    window.addEventListener("beforeunload", onBeforeUnload);
    return () => window.removeEventListener("beforeunload", onBeforeUnload);
  }, [changed]);
};
