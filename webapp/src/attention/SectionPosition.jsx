// In the header of a section of run cards, that stays in view: "3 of 6", and buttons to the previous and next run (k, j)
import { Button, Classes, Tooltip } from "@blueprintjs/core";

import { goToRun, useCurrentRunStore } from "../routing/currentRun";
import { stepCard } from "../viewers/runCards";

const Kbd = ({ children }) => <kbd className={Classes.KEY} style={{ marginLeft: 6 }}>{children}</kbd>;

// runs: the section's, by public id. top: where the page's fixed headers end
export const SectionPosition = ({ runs, top }) => {
  const index = useCurrentRunStore(state => state.run === null ? -1 : runs.indexOf(state.run));
  if (runs.length < 2) return null;
  // from a run of the section, else from its first one
  const step = by => index >= 0 ? stepCard(by, top) : goToRun(runs[0]);
  return <span className="qa-runs-section-position">
    {index >= 0 && <span data-testid="run-position">{index + 1} of {runs.length}</span>}
    <Tooltip content={<>Previous run<Kbd>k</Kbd></>} placement="bottom-end">
      <Button icon="chevron-up" variant="minimal" size="small" aria-label="Previous run" disabled={index < 0} onClick={() => step(-1)}/>
    </Tooltip>
    <Tooltip content={<>Next run<Kbd>j</Kbd></>} placement="bottom-end">
      <Button icon="chevron-down" variant="minimal" size="small" aria-label="Next run" onClick={() => step(1)}/>
    </Tooltip>
  </span>;
};
