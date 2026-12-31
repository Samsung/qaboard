// In the commit bars: a star to save the results shown (commit, batch, filter) as a milestone,
// filled when they are one: its tooltip has the milestone's name, also when people call the row something else. Several: they're
// named before it.
// Phones have no room for the star: the bars' ⋯ menu starts with the same action (CommitMilestoneMenuItem).
import { Button, Classes, Colors, Icon, MenuItem, Position, Tag, Tooltip } from "@blueprintjs/core";

import { copyWithToast } from "../utils/clipboard";
import { milestone_name, milestones_of, comparison_url, summarize_loaded_runs } from "./api";
import { useMilestones } from "./hooks";
import { openMilestoneDialog } from "./MilestoneDialog";


// The milestones of the results a bar shows, and what opens their dialog: to edit the first one, else to save them
const useCommitMilestone = ({ project, project_shown, commit, batch, filter, runs }) => {
  const index = useMilestones(project);
  const results_project = project_shown ?? project;
  const selection = { project: results_project, commit: commit?.id, batch: batch?.label ?? 'default' };
  const exact = milestones_of(index, { ...selection, filter: filter ?? '' });
  const others = milestones_of(index, selection).filter(m => !exact.includes(m));
  const milestone = exact[0];
  // until the commit loads we don't know its runs, its branch or its message, that a new milestone saves
  const disabled = !commit?.id || (!milestone && commit.is_loaded === false);

  const open = () => milestone
    ? openMilestoneDialog({ project, milestone })
    : openMilestoneDialog({
        project,
        runs,
        target: {
          commit, batch: selection.batch, filter: filter ?? '', commit_project: results_project !== project ? results_project : null,
          runs_summary: batch?.outputs ? summarize_loaded_runs(batch.outputs, filter ? batch.filtered?.outputs : undefined) : undefined,
        },
      });
  return { index, exact, others, milestone, disabled, open };
};

const milestone_icon = milestone => <Icon icon={milestone ? (milestone.shared ? 'crown' : 'star') : 'star-empty'} color={milestone ? Colors.GOLD4 : undefined}/>;

// The star's action as a menu item. Same props as the star
export const CommitMilestoneMenuItem = ({ className, ...props }) => {
  const { milestone, disabled, open } = useCommitMilestone(props);
  return <MenuItem
    className={className}
    icon={milestone_icon(milestone)}
    text={milestone ? `Milestone: ${milestone_name(milestone)}` : 'Save as a milestone…'}
    label={milestone ? (milestone.can_edit ? 'edit' : 'details') : undefined}
    disabled={disabled}
    onClick={open}
  />;
};

// new_side: in a reference's row, what the new results' row shows ({project, commit, batch, filter}), to link to the comparison
export const CommitMilestoneButton = ({ new_side, ...props }) => {
  const { filter } = props;
  const { index, exact, others, milestone, disabled, open } = useCommitMilestone(props);
  const new_milestone = new_side?.commit ? milestones_of(index, { ...new_side, batch: new_side.batch ?? 'default', filter: new_side.filter ?? '' })[0] : undefined;
  const tooltip = milestone
    ? <span>Milestone: <strong>{milestone_name(milestone)}</strong>. {milestone.can_edit ? 'Click to edit it, copy its link…' : 'Click for details, its link…'}</span>
    : <span style={{ display: 'inline-block', maxWidth: 280 }}>
        Save as a milestone: keep these results (this batch{filter ? ' and filter' : ''}) to compare with later.
        {others.length > 0 && <><br/><em>This batch has {others.length} milestone{others.length > 1 ? 's' : ''} with another filter: {others.map(milestone_name).join(', ')}.</em></>}
      </span>;
  return <>
    {/* first what only some rows have: the rows' stars are above each other, next to their ⋯ menu */}
    {!!milestone && exact.length > 1 && <Tag
      minimal
      interactive
      onClick={open}
      className="commit-header-optional"
      title={exact.length > 1 ? exact.map(milestone_name).join(', ') : milestone_name(milestone)}
      style={{ alignSelf: 'center', marginRight: 6, maxWidth: 180, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}
    >
      {milestone_name(milestone)}{exact.length > 1 && <span className={Classes.TEXT_MUTED}> +{exact.length - 1}</span>}
    </Tag>}
    {!!milestone && !!new_milestone && new_milestone.id !== milestone.id && <Tooltip content={<span>Copy a link to this comparison: <strong>{milestone_name(new_milestone)}</strong> vs <strong>{milestone_name(milestone)}</strong></span>} position={Position.BOTTOM}>
      <Button
        size="small"
        variant="minimal"
        icon="link"
        className="commit-header-optional"
        style={{ alignSelf: 'center', marginRight: 6 }}
        aria-label="Copy the link to this comparison of milestones"
        onClick={() => copyWithToast(comparison_url(new_milestone, milestone), { what: 'the link to the comparison' })}
      />
    </Tooltip>}
    {/* the focus comes back to the button when the dialog closes: that shouldn't open the tooltip */}
    <Tooltip content={tooltip} position={Position.BOTTOM} openOnTargetFocus={false} disabled={disabled}>
      <Button
        variant="minimal"
        style={{ marginRight: 5 }}
        onClick={open}
        disabled={disabled}
        aria-label={milestone ? `Milestone: ${milestone_name(milestone)}` : "Save as a milestone"}
      >
        {milestone_icon(milestone)}
      </Button>
    </Tooltip>
  </>;
};
