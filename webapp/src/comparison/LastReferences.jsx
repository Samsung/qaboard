// "Compare with the 5 references you had: main, release 1.0, denoise strength 2...", over the results of a commit opened from
// a list. What it says and when: rememberedReferences.js.
import { useEffect, useRef } from "react";
import { Button, Classes } from "@blueprintjs/core";

import { updateSelected } from "../routing/selection";
import { useComparison } from "./useComparison";
import { changeWithUndo } from "../routing/selectionUndo";
import { forget, offer, remember, to_remember, useLastReferences } from "./rememberedReferences";

const max_names = 4;

export const LastReferences = () => {
  const comparison = useComparison();
  const last = useLastReferences(state => state.last);
  const current = to_remember(comparison);
  const key = JSON.stringify(current);
  const commit = comparison.selected.new_commit_id || comparison.new_commit?.id;
  // the commit whose several references this page showed
  const had_several = useRef(null);
  useEffect(() => {
    const several = JSON.parse(key);
    if (several) {
      had_several.current = several.commit;
      remember(several);
    } else if (had_several.current && had_several.current === commit) {
      // removed one by one: they are done with them
      had_several.current = null;
      forget();
    }
  }, [key, commit]);

  const offered = offer(last, comparison);
  if (!offered) return null;
  const { names, changes } = offered;
  const what = names.length === 1 ? 'the other reference you had' : `the ${names.length} references you had`;
  const shown = names.length > max_names ? names.slice(0, max_names - 1) : names;
  const more = names.length - shown.length;
  return <div className="qa-last-references" style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: '4px 8px' }}>
    <Button size="small" variant="outlined" icon="history" text={`Compare with ${what}`} onClick={() => changeWithUndo(() => updateSelected(changes), `Compared with ${what}`, { key: 'last-references', icon: 'history' })}/>
    <span className={Classes.TEXT_MUTED} style={{ fontSize: 12, minWidth: 0 }}>{shown.join(', ')}{more > 0 && ` and ${more} more`}</span>
    <Button size="small" variant="minimal" icon="cross" aria-label="Forget these references" title="Forget these references" onClick={forget}/>
  </div>;
};
