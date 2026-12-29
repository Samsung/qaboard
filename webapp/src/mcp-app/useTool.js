import { useEffect, useState } from "react";

import { callTool, useHost } from "./host";

// What a tool answers, for components: { result } | { error }, {} until the first answer, `loading` while one is on its way.
// args: null asks nothing. keep: until the new answer, the last one stays (a list whose filter changes doesn't blink)
export function useTool(name, args, { keep = false } = {}) {
  const { refreshed } = useHost();
  const key = args ? `${name} ${JSON.stringify(args)}` : null;
  const [answer, setAnswer] = useState({});
  useEffect(() => {
    if (!key) return undefined;
    let current = true;
    const [tool, json] = [key.slice(0, key.indexOf(" ")), key.slice(key.indexOf(" ") + 1)];
    callTool(tool, JSON.parse(json)).then(
      result => current && setAnswer({ key, refreshed, result }),
      error => current && setAnswer({ key, refreshed, error }),
    );
    return () => { current = false; };
  }, [key, refreshed]);
  if (key && answer.key === key) return { result: answer.result, error: answer.error, loading: answer.refreshed !== refreshed };
  return key && keep && answer.result ? { result: answer.result, loading: true } : { loading: !!key };
}
