import React, { useState, useMemo, useCallback, useRef } from "react";
import styled from "styled-components";
import {
  Classes,
  Colors,
  Icon,
  Intent,
  MenuItem,
  Button,
  Tooltip,
} from "@blueprintjs/core";
import {
  Select,
} from "@blueprintjs/select";


import { local_batch_user, pretty_label } from "../../utils/batchName";
import { name_ends } from "../../comparison/names";
import { NonIdealState } from "../states";
import { misses_targets, missed_text, nb_missed } from "../../metrics/missed";


const by_label = ([label1], [label2]) => {
  if (label1 === 'default')
    return -1;
  if (label2 === 'default')
    return 1;
  return label1.localeCompare(label2);
}

const prepare_batch = ({ label, batchData, milestone_batches }) => {
  const outputs = Object.values(batchData.outputs || {}).filter(o => o.output_type !== "optim_iteration")
  const data = batchData.data || {}
  const title = pretty_label(batchData)
  const is_milestone = milestone_batches.includes(label);

  // commits loaded without their runs only have their counts
  const counts_only = outputs.length === 0 && batchData.valid_outputs !== undefined;
  const nb_success = counts_only ? batchData.valid_outputs ?? 0 : outputs.filter(o => !o.is_pending && !o.is_failed).length;
  const nb_failed = counts_only ? batchData.failed_outputs ?? 0 : outputs.filter(o => o.is_failed).length;
  const missed = counts_only ? nb_missed(batchData) : outputs.filter(misses_targets).length;
  const nb_running = counts_only ? batchData.running_outputs ?? 0 : outputs.filter(o => o.is_running).length;
  const nb_total = counts_only ? nb_success + nb_failed + (batchData.pending_outputs ?? 0) : outputs.length;

  const commands = Object.values(data.commands || {});
  // who ran it, unless the label already says it: "root 🏠", not "root 🏠 root"
  const runner = commands[0]?.user ?? null;
  const username = runner !== null && runner === local_batch_user(batchData) ? null : runner;

  return {
    label,
    title,
    is_milestone,
    // plain data: the items are compared as JSON
    status: {
      total: nb_total,
      success: nb_success,
      failed: nb_failed,
      missed,
      running: nb_running,
      iteration: data.optimization ? data.iteration : null,
    },
    username,
    // what the filter input matches
    searchText: [
      title,
      label,
      runner ?? '',
      nb_failed > 0 ? 'failed fail error' : '',
      nb_running > 0 ? 'running' : '',
      nb_success > 0 ? 'success successful' : '',
      data.optimization ? 'optimization tuning' : '',
      data.type === 'local' ? 'local' : 'ci',
    ].join(' ').toLowerCase(),
  };
}

// Defined once: Blueprint's QueryList re-filters the items, resets the active item to the first one
// and scrolls to it whenever `items` or `itemPredicate` change identity. With new ones on each render,
// any re-render (of the navbar, of the page...) made the open menu jump back to the top, e.g. while scrolling.
const filterBatch = (query, batchItem) => batchItem.searchText.includes(query.trim().toLowerCase());

const popoverProps = { minimal: true };
const ctrl_key = typeof navigator !== 'undefined' && /Mac|iPhone|iPad/.test(navigator.platform ?? '') ? '⌘' : 'Ctrl';

const StatusIcon = props => <Icon size={12} style={{ marginLeft: '3px', verticalAlign: '-1px' }} {...props}/>
const Count = styled.span`
  white-space: nowrap;
  & + & {
    margin-left: 8px;
  }
`

const BatchStatus = ({ status }) => {
  const { total, success, failed, missed, running, iteration } = status
  const tuning = iteration !== null && <Count title="Evaluations of this automated tuning so far">{iteration}<StatusIcon icon="repeat"/></Count>
  if (total === 0)
    return tuning || 'no runs'
  return <>
    <Count title={`${success} of ${total} run${total === 1 ? '' : 's'} finished`}>{success}/{total}<StatusIcon icon="tick-circle" intent={Intent.SUCCESS}/></Count>
    {missed > 0 && <Count title={missed_text(missed)}>{missed}<StatusIcon icon="warning-sign" intent={Intent.WARNING}/></Count>}
    {failed > 0 && <Count title={`${failed} failed`}>{failed}<StatusIcon icon="error" intent={Intent.DANGER}/></Count>}
    {running > 0 && <Count title={`${running} running`}>{running}<StatusIcon icon="walk" intent={Intent.PRIMARY}/></Count>}
    {tuning}
  </>
}

// In the comparison header, in words: what's wrong first, then what's left to run. A ✓ only when all ended well: phones
// show it alone (qa-count-text)
const RunsStatus = ({ status }) => {
  const { total, success, failed, missed, running, iteration } = status
  if (total === 0)
    return <BatchStatus status={status}/>
  const left = total - success - failed
  return <>
    {failed > 0
      ? <Count title={`${failed} of ${total} runs failed`}><span style={{ color: 'var(--qa-text-danger)', fontWeight: 600 }}>{failed} failed</span><span className="qa-runs-total"> of {total}</span></Count>
      : <Count title={`${success} of ${total} run${total === 1 ? '' : 's'} finished`}><span className={left === 0 && !missed ? 'qa-count-text' : undefined}>{success}/{total}</span>{left === 0 && !missed && <StatusIcon icon="tick-circle" intent={Intent.SUCCESS}/>}</Count>}
    {missed > 0 && <Count title={`${missed} of ${total} run${total === 1 ? '' : 's'} ${missed === 1 ? 'misses its' : 'miss their'} targets`}><span style={{ color: 'var(--qa-text-warning)', fontWeight: 600 }}>{missed} missed</span></Count>}
    {left > 0 && <Count className="qa-runs-left" title={`${running} running, ${Math.max(0, left - running)} waiting`}>{running > 0 ? `${running} running` : `${left} waiting`}</Count>}
    {iteration !== null && <Count title="Evaluations of this automated tuning so far">{iteration}<StatusIcon icon="repeat"/></Count>}
  </>
}

const BatchLabel = ({ item }) => <>
  {/* whole, on several lines if needed: people choose from it */}
  <div style={{ fontWeight: 500, whiteSpace: 'normal', overflowWrap: 'anywhere' }}>
    {item.is_milestone && <Icon icon="star" size={12} color={Colors.GOLD5} title="Milestone" style={{ marginRight: '4px', verticalAlign: '-1px' }}/>}
    {item.title}
  </div>
  <div className={Classes.TEXT_MUTED} style={{ fontSize: '12px', marginTop: '2px', whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}><BatchStatus status={item.status}/></div>
</>

const Username = ({ item, style }) => item.username
  ? <div className={Classes.TEXT_MUTED} style={{ fontSize: '12px', whiteSpace: 'nowrap', ...style }}>{item.username}</div>
  : null


// Without enough room, a long name loses its middle, "night/den…-gain-0.5", then more of it, "n…0.5": batches often
// differ by their end only. Right-to-left lines overflow at their start: the end's line is one, not the name.
// --start: room for a letter and its "…". The two parts are for the eyes: screen readers get the whole name
const Name = styled.span`
  display: flex;
  flex: 0 1 auto;
  min-width: 0;
  overflow: hidden;
  white-space: pre;
  font-weight: 500;
  > :not(.qa-sr-only) {
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  > :first-child {
    min-width: var(--start, 0);
  }
  > .qa-batch-name-end {
    flex: none;
    max-width: calc(100% - var(--start));
    text-overflow: clip;
    direction: rtl;
  }
`;
const BatchName = ({ name }) => {
  const [start, end] = name_ends(name, 16);
  return <Name className="qa-batch-name" title={name} style={end ? { '--start': `min(22px, ${start.length}ch)` } : undefined}>
    {end ? <>
      <span aria-hidden="true">{start}</span><span aria-hidden="true" className="qa-batch-name-end"><bdi dir="ltr">{end}</bdi></span>
      <span className="qa-sr-only">{name}</span>
    </> : <span>{name}</span>}
  </Name>;
};

// The batch asked for isn't among the commit's, or we don't know yet
const MissingBatch = ({ batch, loading }) => loading
  ? <span className={Classes.SKELETON}>{pretty_label(batch)}</span>
  : <span className={Classes.TEXT_MUTED} style={{ display: 'flex', minWidth: 0, whiteSpace: 'pre' }}><BatchName name={pretty_label(batch)}/> (no results)</span>;

// One line, for the rows of the comparison header: the batch, then how its runs are doing
// (the row says it's a milestone, its batch doesn't need a star)
// in_words: how the runs did in words, never cut: a long name is instead
export const BatchLine = ({ item, in_words = false }) => <span style={{ display: 'flex', alignItems: 'baseline', gap: '6px', minWidth: 0, whiteSpace: 'nowrap' }}>
  <BatchName name={item.title}/>
  <span className={Classes.TEXT_MUTED} style={{ fontSize: '12px', overflow: 'hidden', textOverflow: 'ellipsis', flex: in_words ? 'none' : '0 1 auto' }}>{in_words ? <RunsStatus status={item.status}/> : <BatchStatus status={item.status}/>}</span>
</span>

// The same, from a batch's counts, e.g. of commits loaded without their runs
export const batch_line_item = (batch, label) => ({
  title: pretty_label({ label: label || 'default' }),
  status: {
    total: (batch?.valid_outputs ?? 0) + (batch?.failed_outputs ?? 0) + (batch?.pending_outputs ?? 0),
    success: batch?.valid_outputs ?? 0,
    failed: batch?.failed_outputs ?? 0,
    missed: nb_missed(batch),
    running: batch?.running_outputs ?? 0,
    iteration: null,
  },
});

// "as ref", "+ ref" on the batches: put them in the other row, or add them to the references. For the pointer, the keyboard
// has Shift+Enter and Ctrl+Enter
const BatchButton = styled.span`
  flex: none;
  align-self: center;
  padding: 1px 6px;
  border-radius: 3px;
  font-size: 12px;
  white-space: nowrap;
  color: var(--qa-text);
  box-shadow: inset 0 0 0 1px var(--qa-border);
  &:hover {
    background: color-mix(in srgb, var(--qa-text) 10%, transparent);
  }
`;

// milestone_batches: the labels of the commit's batches that are milestones. compact: on one line
// onAdd(label), for the commit page's rows: compare with another batch too. The menu stays open, to add several
// other: the row a batch can go in instead, {key, label, color, pick(label)}: from new, the reference compared; else new
// shown: the batches compared already, {label: {label, color} of their row}
const SelectBatchesNav = ({ commit, onChange, onAdd, other, shown = {}, batch, milestone_batches, compact = false }) => {
  const batches = commit?.batches;
  const milestones_key = (milestone_batches ?? []).join('\n');
  // Store updates (e.g. project data or commit re-fetched) give us new objects with the same content.
  // Comparing as JSON keeps the same items, to not reset the menu (see `filterBatch`).
  const batchItemsJson = useMemo(
    () => JSON.stringify(
      Object.entries(batches ?? {})
        .sort(by_label)
        .map(([label, batchData]) => prepare_batch({ label, batchData, milestone_batches: milestones_key.split('\n') }))
    ),
    [batches, milestones_key],
  );
  const batchItems = useMemo(() => JSON.parse(batchItemsJson), [batchItemsJson]);
  const selectedBatch = useMemo(
    () => batchItems.find(item => item.label === batch.label) ?? null,
    [batchItems, batch.label],
  );

  // The item highlighted for keyboard navigation. It's controlled so that the menu opens on the selected batch.
  const [activeLabel, setActiveLabel] = useState(batch.label);
  const activeItem = useMemo(
    () => batchItems.find(item => item.label === activeLabel) ?? null,
    [batchItems, activeLabel],
  );
  const onOpening = useCallback(() => setActiveLabel(batch.label), [batch.label]);
  const selectPopoverProps = useMemo(() => ({ ...popoverProps, onOpening }), [onOpening]);

  const select = useRef(null);
  const adds = event => !!onAdd && !!(event?.ctrlKey || event?.metaKey || event?.target?.closest?.('.qa-batch-add'));
  const goes_to_other = event => !!other && !!(event?.shiftKey || event?.target?.closest?.('.qa-batch-other'));
  const onItemSelect = (item, event) => {
    if (!adds(event)) return goes_to_other(event) ? other.pick(item.label) : onChange({ target: { value: item.label } });
    onAdd(item.label);
    // Ctrl+Enter: Blueprint's Select has just asked to close, and has no prop to stay open from the keyboard
    select.current?.setState({ isOpen: true });
  };
  // with the pointer, the popover closes on any click it sees on an item
  const onClickItem = (item, handleClick) => event => {
    if (!adds(event)) return handleClick(event);
    event.stopPropagation();
    onAdd(item.label);
  };

  const renderBatch = (batchItem, { handleClick, modifiers, ref, id }) => (
    <MenuItem
      key={batchItem.label}
      id={id}
      ref={ref}
      roleStructure="listoption"
      onClick={onClickItem(batchItem, handleClick)}
      active={modifiers.active}
      selected={batchItem.label === selectedBatch?.label}
      intent={batchItem.label === selectedBatch?.label ? "primary" : undefined}
      text={
        <div style={{ lineHeight: '1.3', display: 'flex', justifyContent: 'space-between', alignItems: 'baseline', gap: '8px' }}>
          <div style={{ minWidth: 0 }}><BatchLabel item={batchItem} /></div>
          <Username item={batchItem} />
          {/* as in the commits' picker: on the batch highlighted, its place kept on the others */}
          {!!other && batchItem.label !== selectedBatch?.label && <BatchButton
            className="qa-batch-other"
            aria-hidden="true"
            style={{ visibility: modifiers.active ? undefined : 'hidden' }}
            title={`Put ${batchItem.title} in ${other.key === 'new' ? 'new' : `the reference ${other.label}`} instead (Shift+Enter, or Shift+click)`}
          ><span style={{ display: 'inline-block', width: 7, height: 7, marginRight: 4, borderRadius: '50%', background: other.color }}/>as {other.key === 'new' ? 'new' : 'ref'}</BatchButton>}
          {!!onAdd && batchItem.label !== selectedBatch?.label && (shown[batchItem.label] ? <span
            style={{ flex: 'none', alignSelf: 'center', fontSize: 12 }}
            title={`Compared already: ${shown[batchItem.label].label}`}
          ><Icon icon="tick" size={12} style={{ color: shown[batchItem.label].color, verticalAlign: '-1px', marginRight: 3 }}/>added</span> : <BatchButton
            className="qa-batch-add"
            aria-hidden="true"
            title={`Compare with ${batchItem.title} too: add it to the references (${ctrl_key}+Enter, or ${ctrl_key}+click)`}
          >+ ref</BatchButton>)}
        </div>
      }
    />
  );

  const has_batches = batchItems.length > 0;
  // nothing to pick from a commit we could not load
  if (!batches || (commit?.error && !has_batches))
    return <span/>

  // useCommit gives an empty commit while it loads
  const loading = commit?.is_loaded === false && !has_batches;
  return (
    <Tooltip content="This commit has no batches yet" disabled={has_batches || loading}>
    <Select
      ref={select}
      items={batchItems}
      itemsEqual="label"
      itemRenderer={renderBatch}
      itemPredicate={filterBatch}
      onItemSelect={onItemSelect}
      activeItem={activeItem}
      onActiveItemChange={item => setActiveLabel(item?.label ?? null)}
      noResults={
        <NonIdealState
          icon="search"
          title="No batches found"
          description="Try other search terms: a batch, a user, failed, running, local, ci, tuning..."
        />
      }
      popoverProps={selectPopoverProps}
      disabled={!has_batches}
    >
      {compact ? <Button
        endIcon="caret-down"
        size="small"
        variant="minimal"
        disabled={!has_batches}
        style={{ maxWidth: '100%', minWidth: 0 }}
      >
        {/* named by what it shows (WCAG 2.5.3), after what it picks */}
        <span className="qa-sr-only">Batch: </span>
        {selectedBatch ? <BatchLine item={selectedBatch} in_words/>
          : <MissingBatch batch={batch} loading={loading}/>}
      </Button> : <Button
        endIcon="double-caret-vertical"
        disabled={!has_batches}
        style={{ maxWidth: 'var(--batch-select-max-width, 360px)', marginLeft: '5px' }}
      >
        <span className="qa-sr-only">Batch: </span>
        {/* one line, as high as the bar's other controls: the batch, its runs, who started it */}
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'baseline', gap: '8px', width: '100%', minWidth: 0 }}>
          <div style={{ flex: '0 1 auto', minWidth: 0, textAlign: 'left' }}>
            {selectedBatch
              ? <span style={{ display: 'flex', alignItems: 'baseline', minWidth: 0 }}>
                  {selectedBatch.is_milestone && <Icon icon="star" size={12} color={Colors.GOLD5} title="Milestone" style={{ marginRight: '4px', flex: 'none' }}/>}
                  <BatchLine item={selectedBatch} />
                </span>
              : <MissingBatch batch={batch} loading={loading}/>
            }
          </div>
          {selectedBatch && <Username item={selectedBatch} style={{ marginRight: '4px' }} />}
        </div>
      </Button>}
    </Select>
    </Tooltip>
  );
};

export { SelectBatchesNav };
