// The page's header while a simulation is open: which run it is, from its commit and batch to its input and
// configuration. The simulation is about one run: what compares and filters groups of runs (ComparisonHeader.jsx) is
// not here.
import styled from "styled-components";
import { Button, Classes, Icon } from "@blueprintjs/core";

import { useComparison } from "../comparison/useComparison";
import { useSelected } from "../routing/selection";
import { batch_name } from "../utils/batchName";
import { is_placeholder_commit } from "../utils/commits";
import { useCommitTitleParts, commit_title } from "../routing/pageTitle";
import { Ledger } from "../commitPage/ComparisonHeader";
import { CommitId } from "../components/CommitId";
import { CopyLinkButton } from "../components/CopyLinkButton";
import { ledger_padding, ledger_row_height } from "../components/layout";
import { configs_label } from "../components/tuning/params";
import { close_simulation, find_run } from "./request";

const Bar = styled(Ledger)`
  && {
    display: flex;
    align-items: center;
    gap: 8px;
    height: ${ledger_row_height + 2 * ledger_padding}px !important;
    white-space: nowrap;
  }
  ol { display: flex; flex: 1; align-items: center; gap: 8px; min-width: 0; margin: 0; padding: 0; list-style: none; }
  li { display: flex; align-items: center; gap: 8px; min-width: 0; }
  /* the run keeps its room: the commit's message is cut first */
  li:last-child { flex: 0 1 auto; }
  li:first-child { flex: 0 4 auto; }
  li > :is(span, b) { overflow: hidden; text-overflow: ellipsis; }
  .bp6-icon, .qa-row-sha { flex: none; }
  /* phones: the run is what counts */
  @media (max-width: 640px) {
    li:not(:last-child) { display: none; }
  }
`;

const values_label = parameters => Object.entries(parameters ?? {}).map(([key, value]) => `${key}=${typeof value === 'string' ? value : JSON.stringify(value)}`).join(', ');

export const RunHeader = () => {
  const { new_commit: commit } = useComparison();
  const { query } = useSelected();
  const title = commit_title(useCommitTitleParts());
  const { run, batch } = find_run(commit, query.simulation) ?? {};
  const message = commit?.message?.split('\n')[0];
  // runs of a tuning batch differ by them
  const values = values_label(run?.extra_parameters);
  return <Bar className="qa-comparison-header" role="region" aria-label="The run simulated">
    <Button size="small" variant="outlined" icon="arrow-left" text="Runs" onClick={close_simulation}/>
    <ol>
      {!!commit?.id && <li>
        {!!message && !is_placeholder_commit(commit.id) && <span title={message}>{message}</span>}
        <CommitId id={commit.id}/>
      </li>}
      {!!batch && <li><Icon icon="chevron-right" size={12}/><span title="The batch of the run">{batch_name(batch, { with_user: true })}</span></li>}
      {!!run && <li aria-current="true">
        <Icon icon="chevron-right" size={12}/>
        <b title={run.test_input_path}>{run.test_input_path}</b>
        <span className={Classes.TEXT_MUTED}>{configs_label(run.configurations)}</span>
        {!!values && <span className={Classes.TEXT_MUTED} title={values}>{values}</span>}
      </li>}
    </ol>
    <CopyLinkButton size="small" text={run ? `${run.test_input_path}, ${title}` : title}/>
  </Bar>;
};
