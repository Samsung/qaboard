// The page's header while a simulation is open: which run it is, on which branch and commit, and how to go to another one.
// Each is a menu (RunPickers.jsx). The simulation is about one run: what compares and filters groups of runs
// (ComparisonHeader.jsx) is not here, and its batch only sorts the runs in the menu.
import { useState } from "react";
import styled from "styled-components";
import { Button } from "@blueprintjs/core";

import { useComparison } from "../comparison/useComparison";
import { useSelected } from "../routing/selection";
import { useCommitTitleParts, commit_title } from "../routing/pageTitle";
import { Ledger } from "../commitPage/ComparisonHeader";
import { useFeedback } from "../feedback/Feedback";
import { CopyLinkButton } from "../components/CopyLinkButton";
import { ledger_padding, ledger_row_height } from "../components/layout";
import { close_simulation, find_run } from "./request";
import { PixelSign } from "./PixelIcons";
import { BranchPicker, CommitPicker, RunPicker } from "./RunPickers";

const Bar = styled(Ledger)`
  && {
    display: flex;
    align-items: center;
    gap: 18px;
    height: ${ledger_row_height + 2 * ledger_padding}px !important;
    white-space: nowrap;
  }
  .qa-sim-where { display: flex; align-items: center; gap: 6px; min-width: 0; }
  /* the run keeps its room: the commit's message is cut first */
  .qa-sim-where:has([data-testid="simulation-commit"]) { flex: 0 4 auto; }
  .qa-sim-where:has([data-testid="simulation-branch"]) { flex: 0 2 auto; }
  .qa-sim-where .bp6-button { min-width: 0; }
  .qa-sim-where .bp6-button-text { overflow: hidden; text-overflow: ellipsis; }
  > :first-child, > .qa-sim-page { flex: none; }
  > .qa-sim-page { display: flex; align-items: center; gap: 4px; margin-left: auto; }
  /* phones: the run is what counts */
  @media (max-width: 640px) {
    gap: 8px;
    .qa-sim-where:has([data-testid="simulation-commit"], [data-testid="simulation-branch"]), .qa-sim-where > span:first-child { display: none; }
  }
`;

// Its sheets take the palette's color for a second after a click
const CopyRunLink = ({ text }) => {
  const [clicked, setClicked] = useState(false);
  return <CopyLinkButton
    size="small" text={text} icon={<PixelSign name="copy"/>} className="qa-sim-copy" data-clicked={clicked || undefined}
    onClickCapture={() => { setClicked(true); setTimeout(() => setClicked(false), 1000); }}
  />;
};

// The other pages have it at the bottom right (feedback/Feedback.jsx), where it covers the images here
const FeedbackButton = () => {
  const { open, isOpen, offered } = useFeedback();
  return offered && <Button
    size="small" variant="minimal" icon={<PixelSign name="mail"/>} className="qa-sim-copy" aria-label="Send feedback" title="Send feedback to the admins"
    aria-expanded={isOpen} onClick={() => open('simulation')}
  />;
};

export const RunHeader = () => {
  const { new_commit: commit } = useComparison();
  const { query, new_project, project } = useSelected();
  const title = commit_title(useCommitTitleParts());
  const { run, batch } = find_run(commit, query.simulation) ?? {};
  return <Bar className="qa-comparison-header" role="region" aria-label="The run simulated">
    <Button size="small" variant="outlined" icon="arrow-left" text="All runs" title="Close the simulation, back to the commit's runs" onClick={close_simulation}/>
    {!!commit?.id && <BranchPicker project={new_project ?? project} commit={commit} run={run} batch={batch}/>}
    {!!commit?.id && <CommitPicker project={new_project ?? project} commit={commit} run={run} batch={batch}/>}
    {!!commit?.id && <RunPicker commit={commit} run={run}/>}
    <div className="qa-sim-page">
      <FeedbackButton/>
      <CopyRunLink text={run ? `${run.test_input_path}, ${title}` : title}/>
    </div>
  </Bar>;
};
