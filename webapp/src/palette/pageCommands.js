// What the command palette offers on the page people are on, first in its list: the page's views, its layouts, "Next
// regressed run"... Pages say so with usePageCommands(), next to the state their commands change, and the palette knows
// nothing of them. The commit page's: commitCommands.js.
//
// A command is { key, title, icon, run }, and maybe:
// - keywords: other words people may type. subtitle: next to the title, e.g. how many runs
// - shortcut: the key that does the same. It teaches it
// - url: for what's also a link: Ctrl+Enter opens it in a new tab. `run` stays what Enter does
// - suggested: shown before people type. A few per page
import { useLayoutEffect, useRef } from "react";

import { resetAfterEachTest } from "../testState";

// the functions that list each component's commands, in the order they came
const sources = new Set();
resetAfterEachTest(() => sources.clear());

// list: () => commands, false ones are left out. It's only called when the palette opens, not at each render: it may
// look at all the runs of the page
export const usePageCommands = list => {
  const latest = useRef(list);
  useLayoutEffect(() => { latest.current = list });
  useLayoutEffect(() => {
    const source = () => latest.current();
    sources.add(source);
    return () => { sources.delete(source) };
  }, []);
};

export const page_commands = () => [...sources].flatMap(source => source() ?? []).filter(Boolean)
  .map(command => ({ ...command, key: `page-command:${command.key}`, section: 'page_commands' }));
