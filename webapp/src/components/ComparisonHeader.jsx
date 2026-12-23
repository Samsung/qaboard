// The commit page's header: what we compare, one row per side, like a chart's legend.
//
//   ⇅  ● new      [Denoise: lower the threshold          ▾]  D Dana, 2 hr. ago ▾  7e3b91c  [CI 1 failed of 47 ▾]  [⌕ Filter]  ☆ Change ▾ …  | 🔗 ⟳
//   vs ● develop  [Latest on develop · Merge "AWB: faster" ▾]  N Noa, 5 hr. ago ▾   a3f9c21  [CI 48/48 ✓       ▾]  [⌕ Filter]  ☆ Change ▾ …  + Reference
//
// - Every row has the same columns, aligned: the side's name, why it's there (src/comparison/provenance.js) and its
//   commit's message, who and when, the commit's id, its batch, its filter, its actions. References are called by why
//   they're there ("develop", "v2.3 release", "a3f9c21").
// - What a row shows is in outlined fields: the commit, the batch, the filter. The rest is quiet: text, icons.
// - Narrower headers drop what matters least first: the author's name (their avatar stays), then the id and the date.
// - The page's link and refresh (all the results compared) are once, at the end of the first row.
// - In narrow headers the filter gives its room to the messages first: narrower, then an icon that opens on focus.
// - With several references, each row's checkbox says if it's shown: in the image viewers, the metrics and the
//   settings alike. One row is the anchor ⚓, highlighted: what the other results are compared to, images and
//   metrics. By default the reference compared (r / shift r: the next / previous), or the new results (each row's
//   ⚓ button, ?base=new). The new results are always shown. Who is shown and which is the anchor come from
//   useComparison().sides (src/comparison/sides.js): with one reference shown there is no anchor to choose.
// - With several references, each has its row and stays there: selecting one doesn't move it. Past 4 references, they
//   scroll: 3 rows and a half show, the one compared sticks to the top or bottom edge, a footer says how many are out
//   of sight and shows them all (layout.js).
// - Rows are dragged by their name: on the new results to swap them, on another reference to move it there.
//   Keyboard, on a row: F2 renames it, Delete removes it (with an undo), Alt+↑ / Alt+↓ move it.
// - The viewers of two results (wipe, text diffs, flame graphs...) compare new with the reference compared.
// - A row's commit part (its message, branch, why it's there) opens its branch's recent commits, and takes a commit id,
//   a link or a branch; its person part ("Noa, 5 hr. ago") opens recent batches. Pasting a commit id or a link on the
//   page opens the new row's. Shift+Enter puts what's picked in the other row (new's: the reference compared). See
//   HeaderPickers.jsx.
import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import styled from "styled-components";
import { useQueryClient } from "@tanstack/react-query";
import { Button, Classes, Icon, InputGroup, Menu, MenuDivider, MenuItem, Navbar, PopoverNext, Tag, Tooltip } from "@blueprintjs/core";
import { DateTime } from "luxon";

import { CommitNavbar } from "./CommitNavbar";
import { CommitId } from "./CommitId";
import { SideLabel } from "./SideLabel";
import { CommitAvatar } from "./avatars";
import { CopyLinkButton } from "./CopyLinkButton";
import { AddReferencePanel, removeReference, useAddMenu, usePrefetchNeighbors } from "./AddReference";
import { BatchesPick, CommitPick, PickerRow, usePickerFromMenu } from "./HeaderPickers";
import { is_typing } from "./HelpSheet";
import { SelectBatchesNav } from "./tuning/SelectBatches";
import {
  ledger_footer_height, ledger_padding, ledger_row_height, references_height, scrolls,
  shows_reference_bar, useLedgerStore,
} from "./layout";
import { sider_width } from "../AppSider";
import { useComparison, updateSelected, useRefreshCommit, useUrlText } from "../hooks";
import { usePrefsStore } from "../stores/prefs";
import {
  add_reference, duplicate_reference, is_default_name, move_reference, rename_reference, resolved_selection, set_base, set_together_mode,
  handover_of, show_reference, swap_with_top, switch_new_and_reference, toggle_together, update_reference,
} from "../selection";
import { commitQuery } from "../api/queries";
import { errorMessage } from "../api/http";
import { is_milestone_side, owner_name, results_project } from "../milestones/api";
import { available_batch } from "../selectors/batches";
import { anchor_of, match_counts, match_summary } from "../comparison/sides";
import { reference_branch_of } from "../defaults";
import { toaster } from "../toaster";
import { useCommitTitleParts, commit_title, runs_status, runs_summary } from "../pageTitle";
import { formatDateTime, toRelative } from '../utils/dates';
import { is_placeholder_commit, placeholder_hint } from "../utils";


const Ledger = styled(Navbar)`
  --qa-ledger-bg: #ffffff;
  .bp6-dark & {
    --qa-ledger-bg: #2f343c;
  }
  position: fixed !important;
  top: 0 !important;
  height: auto !important;
  padding: ${ledger_padding}px 12px ${ledger_padding}px calc(${sider_width} + var(--qa-menu-room) + 8px) !important;
  display: grid;
  /* slot, name, context (why, message), who and when, commit id, batch, filter, actions */
  grid-template-columns: minmax(30px, max-content) minmax(60px, max-content) minmax(0, 1fr) max-content max-content minmax(110px, max-content) max-content max-content;
  column-gap: 10px;
  align-items: center;
  container: commit-header / inline-size;

  .qa-row, .qa-refs {
    grid-column: 1 / -1;
    display: grid;
    grid-template-columns: subgrid;
  }
  .qa-row {
    align-items: center;
    height: ${ledger_row_height}px;
    margin: 0 -6px;
    padding: 0 6px;
    border-radius: 4px;
    position: relative;
  }
  .qa-row:focus-visible {
    outline: 2px solid var(--qa-intent-primary);
    outline-offset: -2px;
  }
  .qa-row + .qa-row::before, .qa-refs::before, .qa-refs .qa-row::before {
    content: "";
    position: absolute;
    top: 0;
    left: 6px;
    right: 6px;
    border-top: 1px solid var(--qa-border);
    opacity: .6;
  }
  .qa-refs .qa-row:first-child::before {
    display: none;
  }
  .qa-refs {
    position: relative;
    margin: 0 -6px;
    padding: 0 6px;
    overflow-y: auto;
    overscroll-behavior: contain;
    scrollbar-width: thin;
  }
  .qa-refs .qa-row {
    margin: 0;
    padding: 0;
  }
  .qa-row.is-selected {
    background: color-mix(in srgb, var(--side-color) 7%, var(--qa-ledger-bg));
  }
  /* while scrolling, the reference compared stays in sight, at the top or bottom edge */
  .qa-refs .qa-row.is-compared {
    position: sticky;
    top: 0;
    bottom: 0;
    z-index: 2;
  }
  .qa-row.is-dragged {
    opacity: .4;
  }
  .qa-row.drop-swap {
    outline: 2px dashed var(--qa-intent-primary);
    outline-offset: -2px;
  }
  .qa-row.drop-before {
    box-shadow: inset 0 2px 0 var(--qa-intent-primary);
  }
  .qa-row.drop-after {
    box-shadow: inset 0 -2px 0 var(--qa-intent-primary);
  }
  .qa-row-slot {
    display: flex;
    align-items: center;
    justify-content: center;
    gap: 5px;
    color: var(--qa-text-muted);
    font-size: 12px;
  }
  .qa-row-label {
    display: flex;
    min-width: 0;
  }
  .qa-row-label[draggable="true"] {
    cursor: grab;
  }
  .qa-row-label > * {
    margin-right: 0 !important;
  }
  .qa-sha {
    border: 0;
    background: none;
    padding: 2px 4px;
    margin: 0 -4px;
    border-radius: 3px;
    font-size: 12px;
    color: var(--qa-text-muted);
    cursor: copy;
  }
  .qa-sha:hover {
    color: var(--qa-text);
    background: color-mix(in srgb, var(--qa-text) 8%, transparent);
  }
  .qa-row-context {
    display: flex;
    align-items: center;
    min-width: 0;
    white-space: nowrap;
    overflow: hidden;
    /* clipped, never scrolled: focusing a picker part (HeaderPickers.jsx) would scroll the row sideways. The parts'
       hover background shows past the edges */
    overflow: clip;
    overflow-clip-margin: 4px;
    color: var(--qa-text-muted);
  }
  .qa-row-context b {
    color: var(--qa-text);
    font-weight: 600;
    flex: none;
  }
  .qa-row-context .qa-sep {
    margin: 0 6px;
    opacity: .6;
    flex: none;
  }
  .qa-row-context .qa-text {
    overflow: hidden;
    text-overflow: ellipsis;
    min-width: 0;
    flex: 0 1 auto;
  }
  .qa-row-context .qa-main {
    color: var(--qa-text);
  }
  .qa-row-context .qa-optional {
    flex: none;
  }
  /* a long branch is cut before the message is */
  .qa-row-context .qa-branch {
    flex: 0 4 auto;
    min-width: 70px;
    max-width: 45%;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  .qa-row-who {
    display: flex;
    align-items: center;
    min-width: 0;
    white-space: nowrap;
    color: var(--qa-text-muted);
  }
  /* the parts of a row that open a picker (HeaderPickers.jsx): a caret says they're buttons. The commit and the batch,
     what the row shows, are outlined like fields */
  .qa-pick {
    all: unset;
    box-sizing: border-box;
    display: inline-flex;
    align-items: center;
    min-width: 0;
    overflow: hidden;
    white-space: nowrap;
    padding: 1px 4px 1px 6px;
    border-radius: 4px;
    cursor: pointer;
    color: inherit;
    transition: background .1s, box-shadow .1s;
  }
  .qa-pick-commit, .qa-row-batch .bp6-button {
    height: 24px;
    box-shadow: inset 0 0 0 1px color-mix(in srgb, var(--qa-text) 18%, transparent);
  }
  /* as wide as its column: the rows' fields line up */
  .qa-pick-commit {
    flex: 1 1 auto;
  }
  .qa-pick-commit .qa-pick-caret {
    margin-left: auto;
    padding-left: 4px;
  }
  .qa-pick-batches {
    flex: none;
    gap: 5px;
  }
  .qa-pick:hover, .qa-pick.is-open {
    background: color-mix(in srgb, var(--qa-text) 7%, transparent);
    box-shadow: inset 0 0 0 1px color-mix(in srgb, var(--qa-text) 30%, transparent);
  }
  /* says the part opens a list, clearer on the part hovered */
  .qa-pick-caret {
    flex: none;
    margin-left: 2px;
    color: var(--qa-text-muted);
    opacity: .75;
    transition: opacity .1s;
  }
  .qa-pick:hover .qa-pick-caret, .qa-pick.is-open .qa-pick-caret, .qa-pick:focus-visible .qa-pick-caret {
    opacity: 1;
  }
  .qa-pick:hover .qa-text, .qa-pick.is-open .qa-text, .qa-pick-batches:hover, .qa-pick-batches.is-open {
    color: var(--qa-text);
  }
  .qa-pick:focus-visible {
    outline: 2px solid var(--qa-intent-primary);
    outline-offset: -2px;
  }
  .qa-visually-hidden {
    position: absolute;
    width: 1px;
    height: 1px;
    overflow: hidden;
    clip-path: inset(50%);
    white-space: nowrap;
  }
  .qa-row-batch {
    min-width: 0;
    display: flex;
  }
  /* as wide as its column too, unless a tag follows */
  .qa-row-batch > .bp6-popover-target:first-child, .qa-row-batch > .bp6-popover-target:first-child > .bp6-popover-target {
    display: flex;
    flex: 1 1 auto;
    min-width: 0;
  }
  .qa-row-batch .bp6-button {
    flex: 1 1 auto;
  }
  .qa-row-batch .bp6-button-text {
    flex: 1 1 auto;
    min-width: 0;
    text-align: left;
  }
  /* a long name is cut, never how its runs did */
  .qa-row-batch .qa-batch-name {
    max-width: 200px;
  }
  /* the filter gives its room to the commits' messages first: narrower, then an icon that opens when focused */
  .qa-row-filter {
    min-width: 0;
  }
  .qa-row-filter .bp6-input-group {
    width: 220px;
    transition: width .15s;
  }
  /* a click on the icon focuses the field: narrow, the icon is all there is */
  .qa-row-filter .bp6-input-group > .bp6-icon {
    pointer-events: none;
  }
  .qa-filter-count {
    display: inline-block;
    font-size: 12px;
    line-height: 24px;
    padding: 0 4px;
    color: var(--qa-text-muted);
    white-space: nowrap;
  }
  .qa-filter-count.is-none {
    color: var(--qa-intent-warning, #c87619);
    font-weight: 600;
  }
  .qa-row-actions {
    display: flex;
    align-items: center;
    justify-content: flex-end;
  }
  /* what's about the page, not a row: its link and refresh at the end of the first row, "+ Reference" at the end of
     the last. The other rows keep their place */
  .qa-row-end {
    display: inline-flex;
    align-items: center;
    justify-content: flex-end;
    flex: none;
    box-sizing: border-box;
    width: 114px;
    height: 24px;
    margin-left: 6px;
  }
  /* results from another project: its name is cut from the left, its end is what usually differs */
  .qa-project {
    flex: 0 1 auto;
    min-width: 72px;
    max-width: 240px;
    margin-right: 6px;
  }
  .qa-project-name {
    display: block;
    overflow: hidden;
    white-space: nowrap;
    text-overflow: ellipsis;
    direction: rtl;
    text-align: left;
  }
  /* the actions are in the same places on every row: those a row doesn't have leave their place */
  .qa-action-slot {
    display: inline-block;
    width: 24px;
    flex: none;
  }
  /* a row's Change menu: its caret like the pickers' (.qa-pick-caret) */
  .qa-change .bp6-icon {
    color: var(--qa-text-muted);
  }
  .qa-row-hover {
    opacity: 0;
  }
  .qa-row:hover .qa-row-hover, .qa-row:focus-within .qa-row-hover {
    opacity: 1;
  }
  /* as wide as the swap button above it */
  .qa-shown-slot {
    display: grid;
    place-items: center;
    width: 24px;
  }
  .qa-shown {
    display: block;
    width: 15px;
    height: 15px;
    margin: 0;
    cursor: pointer;
    accent-color: var(--side-color);
  }
  /* always shown: checked, in its color, and it doesn't change */
  .qa-shown[aria-disabled="true"] {
    cursor: not-allowed;
  }
  /* hidden, still on the page */
  .qa-row.is-hidden .qa-side-label-wrap, .qa-row.is-hidden .qa-row-context, .qa-row.is-hidden .qa-row-who, .qa-row.is-hidden .qa-row-sha {
    opacity: .5;
  }
  /* ⚓: makes the row the anchor. Faint on the other rows, filled with the row's color on the anchor */
  .qa-anchor {
    all: unset;
    box-sizing: border-box;
    display: grid;
    place-items: center;
    width: 20px;
    height: 20px;
    border-radius: 50%;
    cursor: pointer;
    color: var(--qa-text-muted);
    box-shadow: inset 0 0 0 1px var(--qa-border);
  }
  .qa-anchor:hover {
    color: var(--side-color);
    box-shadow: inset 0 0 0 1px var(--side-color);
  }
  .qa-anchor:focus-visible {
    outline: 2px solid var(--side-color);
    outline-offset: 1px;
  }
  .qa-anchor[aria-pressed="true"] {
    cursor: default;
    color: #fff;
    background: var(--side-color);
    box-shadow: none;
  }
  .qa-row.is-base {
    background: color-mix(in srgb, var(--side-color) 9%, var(--qa-ledger-bg));
    box-shadow: inset 3px 0 0 var(--side-color);
  }
  .qa-refs .qa-row.is-base {
    position: sticky;
    top: 0;
    bottom: 0;
    z-index: 2;
  }
  .qa-badge {
    flex: none;
    margin-left: 6px;
    padding: 0 6px;
    border-radius: 9px;
    font-size: 11px;
    line-height: 18px;
    font-weight: 600;
    color: var(--qa-text-muted);
    box-shadow: inset 0 0 0 1px var(--qa-border);
  }
  .qa-badge.is-base {
    color: var(--qa-text);
    box-shadow: inset 0 0 0 1px var(--side-color);
    background: color-mix(in srgb, var(--side-color) 15%, transparent);
  }
  .qa-row-context {
    position: relative;
  }
  .qa-swap {
    width: 24px;
    height: 24px;
    min-width: 24px;
    min-height: 24px;
    border-radius: 50%;
  }
  .qa-footer {
    grid-column: 1 / -1;
    display: flex;
    align-items: center;
    gap: 10px;
    height: ${ledger_footer_height}px;
    padding-left: 40px;
    font-size: 12px;
    color: var(--qa-text-muted);
    border-top: 1px solid var(--qa-border);
    position: relative;
  }
  /* there's more below: the last rows fade */
  .qa-footer.has-below::before {
    content: "";
    position: absolute;
    left: 0;
    right: 0;
    bottom: 100%;
    height: 18px;
    pointer-events: none;
    background: linear-gradient(transparent, var(--qa-ledger-bg));
  }
  .qa-footer b {
    color: var(--qa-text);
  }
  @container commit-header (max-width: 1400px) {
    .qa-row-filter .bp6-input-group {
      width: 160px;
    }
  }
  @container commit-header (max-width: 1150px) {
    .qa-row-filter .bp6-input-group {
      width: 30px;
    }
    .qa-row-filter.is-filtering .bp6-input-group {
      width: 150px;
    }
    .qa-row-filter .bp6-input-group:not(:focus-within) .qa-filter-help {
      display: none;
    }
    .qa-row-filter .bp6-input-group:focus-within {
      width: 200px;
    }
    .qa-row-filter:not(.is-filtering) .bp6-input-group:not(:focus-within) {
      input {
        cursor: pointer;
        padding-right: 0 !important;
      }
      input::placeholder {
        color: transparent;
      }
      .bp6-input-action {
        display: none;
      }
    }
  }
  @container commit-header (max-width: 1250px) {
    .qa-hide-medium {
      display: none;
    }
    /* the avatar says who. Screen readers still read the name */
    .qa-who-name {
      position: absolute;
      width: 1px;
      height: 1px;
      overflow: hidden;
      clip-path: inset(50%);
    }
  }
  @container commit-header (max-width: 1150px) {
    .qa-row-end {
      width: 58px;
    }
    .qa-row-end.has-actions {
      border-left: 1px solid var(--qa-border);
    }
    .qa-row-end .bp6-button-text {
      display: none;
    }
  }
  @container commit-header (max-width: 1000px) {
    /* the id's cell stays, empty: the next cells keep their columns */
    .qa-hide-narrow, .qa-row-sha > * {
      display: none;
    }
  }
  /* the Change menu keeps its name as long as it can: a caret alone doesn't say what it opens */
  @container commit-header (max-width: 760px) {
    .qa-change .bp6-button-text {
      display: none;
    }
    .qa-change {
      padding: 0;
      min-width: 24px;
    }
  }
  /* phones: the rows keep their name, batch, filter and menus. The commit's message and the milestone, link,
     reload and "+" buttons go away (the menus have the rest), names are cut, and the batch fades out at its end
     rather than going under the buttons. The columns' cells stay, empty: the next cells keep their columns */
  @media (max-width: 640px) {
    && {
      grid-template-columns: minmax(24px, max-content) fit-content(84px) 0 0 0 minmax(0, 1fr) max-content max-content;
      column-gap: 4px;
    }
    /* (hidden, not gone: the pickers the menus open are placed from them) */
    .qa-row-context, .qa-row-who {
      overflow: hidden;
      visibility: hidden;
    }
    .qa-row-label {
      overflow: hidden;
    }
    .qa-row-label > *, .qa-row-label .commit-header-side {
      min-width: 0;
      max-width: 100%;
    }
    .qa-row-label .qa-side-edit {
      display: none;
    }
    .qa-row-batch {
      overflow: hidden;
      mask-image: linear-gradient(to left, transparent, #000 12px);
    }
    .qa-row-batch .bp6-button {
      box-shadow: none;
      padding: 0 2px;
      gap: 2px;
    }
    .qa-row-milestone, .qa-row-end, .qa-runs-total, .qa-runs-left, .qa-row-batch .qa-match {
      display: none;
    }
    /* the filter: an icon, or its text when there is one. Focused, it takes the whole row (the row's name, batch and
       menus are behind it, the next cells keep their columns), and the help, a tooltip taller than the screen, goes:
       its text is in the filter's title */
    .qa-row-filter {
      min-width: 30px;
    }
    .qa-row-filter .bp6-input-group:focus-within {
      position: absolute;
      z-index: 2;
      top: 50%;
      left: 6px;
      right: 6px;
      width: auto;
      transform: translateY(-50%);
      transition: none;
    }
    .qa-row-filter .qa-filter-help {
      display: none;
    }
  }
`;

// short ("5 hr. ago"): the commits' messages need the room
const ago = date => date ? toRelative(DateTime.fromISO(date, { zone: 'utc' }), { style: 'short' }) : null;
const Sep = () => <span className="qa-sep">·</span>;
// after a commit's message
const Branch = ({ branch }) => branch
  ? <span className="qa-optional qa-branch qa-hide-medium" title={branch}><Sep/><Icon icon="git-branch" size={12} style={{ verticalAlign: '-1px', marginRight: 3 }}/>{branch}</span>
  : null;
// "Noa, 5 hr. ago", the date in full in the tooltip
// It opens recent batches (HeaderPickers.jsx)
const WhoWhen = ({ commit }) => {
  const name = commit?.committer_name;
  const when = ago(commit?.authored_datetime);
  if (!name && !when) return null;
  const date = when && formatDateTime(DateTime.fromISO(commit.authored_datetime, { zone: 'utc' }).toLocal());
  return <BatchesPick about={[name, date].filter(Boolean).join(', ')}>
    {/* its title is the name too: it would be read twice */}
    {!!name && <span aria-hidden><CommitAvatar size="18px" commit={commit} alt=""/></span>}
    <span>
      {!!name && <span className="qa-who-name">{name}{when ? ',' : ''}</span>}{' '}
      {!!when && <span className="qa-hide-narrow">{when}</span>}
    </span>
  </BatchesPick>;
};
const Message = ({ commit }) => commit?.message
  ? <span className="qa-text qa-main" title={commit.message}>{commit.message.split('\n')[0]}</span>
  : null;

// What we say about the new commit: its message, its branch unless it's the reference branch.
// The placeholder commit of runs outside git has none of those: whose runs they are (normalize_commit)
const NewContext = ({ commit, reference_branch }) => {
  if (!commit?.message) return null;
  if (is_placeholder_commit(commit.id)) return <CommitPick>
    <span className="qa-text qa-main" title={placeholder_hint}>{commit.message}</span>
  </CommitPick>;
  return <CommitPick>
    <Message commit={commit}/>
    {commit.branch !== reference_branch && <Branch branch={commit.branch}/>}
  </CommitPick>;
};

// What tells milestones apart, among those compared: their group, who saved them (when it's not the same for all)
export const milestone_fields = milestones => {
  const varies = field => milestones.length < 2 || new Set(milestones.map(m => field(m) ?? '')).size > 1;
  return { group: varies(m => m.group), owner: varies(owner_name) };
};

// A milestone: its group, then its notes (else its commit's message)
const MilestoneContext = ({ milestone, commit, fields }) => {
  const notes = milestone.notes?.trim();
  const text = notes ? notes.split('\n')[0] : commit?.message?.split('\n')[0];
  const title = [notes, commit?.message && `Commit: ${commit.message}`].filter(Boolean).join('\n\n');
  return <>
    <Icon icon="star" size={12} style={{ color: 'var(--qa-export-settings)', marginRight: 6, flex: 'none' }} title="A milestone"/>
    {fields?.group && !!milestone.group && <><span className="qa-optional">{milestone.group}</span><Sep/></>}
    {text ? <span className={`qa-text ${notes ? 'qa-main' : ''}`} title={title}>{text}</span> : <b>Milestone</b>}
  </>;
};
// ...and who saved it, when
const MilestoneSaved = ({ milestone, fields }) => {
  const owner = fields?.owner ? owner_name(milestone) : null;
  const saved = ago(milestone.created_at);
  return owner || saved ? <span className="qa-hide-narrow">saved {owner ? `by ${owner} ` : ''}{saved}</span> : null;
};

// Why a reference is there, in words, then its commit
// reference: from useComparison().references. fields: see milestone_fields
const why_text = (reference, commit, new_label, fields) => {
  const origin = reference?.origin;
  if (reference?.milestone) return <MilestoneContext milestone={reference.milestone} commit={commit} fields={fields}/>;
  // why, then the commit's message: they open the branch's commits
  const then = why => <CommitPick><b>{why}</b><Sep/><Message commit={commit}/></CommitPick>;
  switch (origin?.kind) {
    case 'loading': return <span className={Classes.SKELETON}>Latest on the reference branch</span>;
    case 'error': return <><Tag minimal intent="danger" icon="error" style={{ marginRight: 6 }}>Error</Tag><span className="qa-text" title={String(reference.error ?? '')}>Could not load this commit{reference.error ? `: ${reference.error}` : ''}</span></>;
    case 'latest': return then(`Latest on ${origin.branch}`);
    case 'behind': return then(`Older on ${origin.branch}`);
    case 'on-branch': return then(`On ${origin.branch}`);
    case 'earlier': return then('Earlier on this branch');
    case 'later': return then('Later on this branch');
    case 'same-commit': return <CommitPick><b>Same commit as {new_label}</b><span className="qa-text">, another batch or filter</span></CommitPick>;
    case 'same-runs': return <CommitPick><b>The same runs as {new_label}</b><span className="qa-text">: nothing to compare</span></CommitPick>;
    default: return commit?.message
      ? <CommitPick><Message commit={commit}/><Branch branch={commit.branch}/></CommitPick>
      : null;
  }
};
// Who and when, next to it: the commit's author, or who saved the milestone. Same commit as new: its row says it
const who_of = (reference, commit, fields) => {
  if (reference?.milestone) return <MilestoneSaved milestone={reference.milestone} fields={fields}/>;
  if (['loading', 'error', 'same-commit', 'same-runs'].includes(reference?.origin?.kind)) return null;
  return <WhoWhen commit={commit}/>;
};

// Keyboard on a row (not while typing): F2 renames it, Delete removes it, Alt+↑ / Alt+↓ move it
const row_keys = actions => event => {
  if (is_typing(event.target) || event.defaultPrevented) return;
  if (event.key === 'F2') {
    event.preventDefault();
    event.currentTarget.querySelector('.qa-row-label [role="button"]')?.click();
  } else if ((event.key === 'Delete' || event.key === 'Backspace') && actions.remove) {
    event.preventDefault();
    actions.remove();
  } else if (event.altKey && (event.key === 'ArrowUp' || event.key === 'ArrowDown') && actions.move) {
    event.preventDefault();
    actions.move(event.key === 'ArrowUp' ? -1 : 1);
  }
};

// The filter of a reference that isn't the one compared: it filters its images in the image viewers
const ReferenceFilter = ({ reference, onChange }) => {
  const [text, onTextChange] = useUrlText(reference.filter ?? '', onChange);
  return <InputGroup
    size="small"
    value={text}
    intent={text ? 'primary' : 'default'}
    placeholder="Filter runs…"
    aria-label={`Filter the runs of ${reference.display_label}`}
    onChange={onTextChange}
    leftIcon="filter"
    rightElement={text ? <Button size="small" variant="minimal" icon="cross" aria-label="Clear the filter" onClick={() => onTextChange('')}/> : undefined}
  />;
};

// Whether a row's results show: in the image viewers, the metrics and the settings.
// `locked`: always shown (the reference compared while it's the anchor, or the last one shown): checked, and it says
// why instead of changing
const ShownCheckbox = ({ name, checked, locked = false, onChange }) => <Tooltip
  content={locked
    ? 'Always shown: the anchor, or the last reference shown'
    : checked ? `Shown in the image viewers and the metrics: uncheck to hide ${name} without removing it` : `Hidden, still on the page: check to show ${name} in the image viewers and the metrics`}
  hoverOpenDelay={300}
  className="qa-shown-slot"
>
  <input
    type="checkbox"
    className="qa-shown"
    checked={checked}
    aria-disabled={locked || undefined}
    aria-label={locked ? `${name} is always shown` : `Show ${name}`}
    onChange={locked ? () => {} : onChange}
  />
</Tooltip>;

// Makes a row the anchor, filled on the row that is
const AnchorButton = ({ name, is_anchor, onClick }) => <Tooltip
  content={is_anchor
    ? <span><b>{name}</b> is the anchor: what the other results are compared to, images and metrics. <kbd>r</kbd>: the next reference</span>
    : <span>Make <b>{name}</b> the anchor: what the other results are compared to. <kbd>r</kbd>: the next reference</span>}
  hoverOpenDelay={300}
>
  <button type="button" className="qa-anchor" aria-pressed={is_anchor} aria-label={is_anchor ? `${name} is the anchor` : `Make ${name} the anchor`} onClick={is_anchor ? undefined : onClick}>
    <Icon icon="anchor" size={11}/>
  </button>
</Tooltip>;

// After the name of the anchor's row
const AnchorBadge = () => <span className="qa-badge is-base">anchor</span>;

// How the new runs found their run in a reference: said when some differ, e.g. another configuration
const other_than = { configurations: 'another configuration', platform: 'on another platform', test_input_path: 'another input', extra_parameters: 'other parameters' };
const inputs = n => `${n} input${n === 1 ? '' : 's'}`;
const MatchTag = ({ counts, name, new_label, onClick }) => {
  const text = counts ? match_summary(counts) : '';
  if (!text) return null;
  return <Tooltip hoverOpenDelay={300} content={<div style={{ maxWidth: 340 }}>
    {Object.entries(counts.differences).filter(([, n]) => n > 0).map(([field, n]) =>
      <div key={field}><b>{name}</b> ran {other_than[field]} than {new_label} on {n} of {inputs(counts.total)}.</div>)}
    {counts.missing > 0 && <div><b>{name}</b> has no run for {counts.missing} of {inputs(counts.total)}.</div>}
    <div>Runs say it with a ≠ tag. Click a run's name to pick its reference run.</div>
  </div>}>
    <Tag minimal intent="warning" interactive={!!onClick} onClick={onClick} className="qa-match" style={{ marginLeft: 4, flex: 'none' }}>{text}</Tag>
  </Tooltip>;
};

// A reference that isn't the one compared: what it is, its batch and filter, and actions
const OtherReference = ({ reference, new_label, fields, actions, together_mode, shown, anchor_button, row, handle, add_button, match }) => {
  const batch_label = reference.commit?.batches ? available_batch(reference.commit, reference.batch) : reference.batch;
  // users named it; else what we call it
  const label = reference.label && !is_default_name(reference.label) && !reference.milestone ? reference.label : '';
  // "Other commits…", "Recent batches…": the row's pickers, once the menu has closed
  const menu_picker = usePickerFromMenu(reference.index);
  // "Rename": its name field opens once the menu has closed
  const [rename_after_close, setRenameAfterClose] = useState(false);
  const [menu_open, setMenuOpen] = useState(false);
  const element = useRef(null);
  const menu_button = useRef(null);
  // unchecked: still on the page. One at a time, the others just wait for their turn
  const hidden = together_mode === 'all' && !shown;
  return <div
    ref={element}
    className={`qa-row is-other ${hidden ? 'is-hidden' : ''} ${row.className}`}
    style={{ '--side-color': reference.color.css }}
    data-index={reference.index}
    tabIndex={-1}
    {...row.props}
  >
    <span className="qa-row-slot">
      <ShownCheckbox name={reference.display_label} checked={shown} onChange={actions.toggle}/>
      {anchor_button}
    </span>
    <span className="qa-row-label qa-side-label-wrap" {...handle}>
      <SideLabel color={reference.color.css} label={label} fallback={reference.default_label} onRename={actions.rename}/>
      {hidden && <span className="qa-badge" title="Hidden from the image viewers and the metrics, still on the page: check its box to show it">hidden</span>}
    </span>
    <span className="qa-row-context">{why_text(reference, reference.commit, new_label, fields)}</span>
    <span className="qa-row-who">{who_of(reference, reference.commit, fields)}</span>
    <CommitId id={reference.commit?.id ?? reference.commit_id}/>
    <span className="qa-row-batch">
      <SelectBatchesNav commit={reference.commit} batch={{ label: batch_label || 'default' }} onChange={actions.setBatch} compact/>
      {match}
    </span>
    <span className={`qa-row-filter ${reference.filter ? 'is-filtering' : ''}`}>
      <ReferenceFilter reference={reference} onChange={actions.setFilter}/>
    </span>
    <span className="qa-row-actions">
      <PopoverNext placement="bottom-end" isOpen={menu_open} onInteraction={open => {
        if (open) setRenameAfterClose(false);
        setMenuOpen(open);
      }} shouldReturnFocusOnClose={false} onClosed={node => {
        if (menu_picker.onClosed()) return;
        if (rename_after_close) {
          setRenameAfterClose(false);
          element.current?.querySelector('.qa-row-label [role="button"]')?.click();
          return;
        }
        // The menu fades out for 300 ms: it takes the focus back only if it still has it. Else a name field opened
        // meanwhile, e.g. right after "Compare with a copy", would lose the focus and close.
        const focused = document.activeElement;
        if (!focused || focused === document.body || node?.contains(focused)) menu_button.current?.focus();
      }} content={<Menu>
        <MenuItem icon="git-commit" text={reference.commit?.branch ? `Other commits on ${reference.commit.branch.replace(/^origin\//, '')}…` : 'Other commits…'} onClick={() => menu_picker.open('commits')}/>
        <MenuItem icon="history" text="Recent batches…" onClick={() => menu_picker.open('batches')}/>
        <MenuDivider/>
        <MenuItem icon="anchor" text="Make it the anchor" onClick={actions.setBase}/>
        <MenuItem icon="comparison" text={`Compare ${new_label} with it`} label="r" onClick={actions.select}/>
        <MenuItem icon="swap-vertical" text={`Swap with ${new_label}`} disabled={!actions.swap} onClick={actions.swap}/>
        <MenuItem icon="duplicate" text="Compare with a copy" label="to change its batch or filter" onClick={actions.duplicate}/>
        <MenuItem icon="edit" text="Rename" label="F2" onClick={() => {
          setRenameAfterClose(true);
          setMenuOpen(false);
        }}/>
        <MenuItem icon="arrow-up" text="Move up" label="Alt ↑" disabled={!actions.canMove(-1)} onClick={() => actions.move(-1)} shouldDismissPopover={false}/>
        <MenuItem icon="arrow-down" text="Move down" label="Alt ↓" disabled={!actions.canMove(1)} onClick={() => actions.move(1)} shouldDismissPopover={false}/>
        <MenuDivider/>
        <MenuItem icon={together_mode === 'all' ? 'layers' : 'grid-view'} text={together_mode === 'all' ? 'Show one reference at a time' : 'Show the references together'} onClick={actions.toggleMode}/>
        <MenuItem icon="cross" text="Remove" label="Del" onClick={actions.remove}/>
      </Menu>}>
        <Button ref={menu_button} size="small" variant="minimal" icon="more" className={Classes.TEXT_MUTED} aria-label={`Actions on ${reference.display_label}`}/>
      </PopoverNext>
      <span className="qa-row-end">{add_button}</span>
    </span>
  </div>;
};


// The references' rows past max_rows: they scroll, the footer says how many are out of sight
const ScrollingReferences = ({ references, ref_index, children, add_button }) => {
  const expanded = useLedgerStore(state => state.expanded);
  const setExpanded = useLedgerStore(state => state.setExpanded);
  const ref = useRef(null);
  const [out_of_sight, setOutOfSight] = useState({ above: 0, below: 0 });
  const measure = () => {
    const element = ref.current;
    if (!element) return;
    const above = Math.round(element.scrollTop / ledger_row_height);
    const below = Math.max(0, Math.ceil((element.scrollHeight - element.clientHeight - element.scrollTop) / ledger_row_height - 0.05));
    if (above !== out_of_sight.above || below !== out_of_sight.below) setOutOfSight({ above, below });
  };
  useLayoutEffect(measure);
  // the reference compared is in sight, e.g. after r
  useEffect(() => {
    ref.current?.querySelector(`[data-index="${ref_index}"]`)?.scrollIntoView?.({ block: 'nearest' });
  }, [ref_index, expanded]);
  const height = references_height(references, expanded) - ledger_footer_height;
  const { above, below } = out_of_sight;
  return <>
    <div className="qa-refs" ref={ref} onScroll={measure} style={{ maxHeight: height }} role="group" aria-label="The references">
      {children}
    </div>
    <div className={`qa-footer ${below > 0 ? 'has-below' : ''}`}>
      <span><b>{references.length} references</b>{(above > 0 || below > 0) && <>{' · '}{[below > 0 && `${below} more below`, above > 0 && `${above} above`].filter(Boolean).join(', ')}</>}</span>
      <Button
        size="small" variant="minimal" endIcon={expanded ? 'chevron-up' : 'chevron-down'}
        onClick={() => setExpanded(!expanded)}
        style={{ minHeight: 20, fontSize: 12 }}
      >{expanded ? 'Show fewer' : 'Show all'}</Button>
      <span style={{ marginLeft: 'auto', paddingRight: 6 }}>{add_button}</span>
    </div>
  </>;
};


export const ComparisonHeader = () => {
  const queryClient = useQueryClient();
  const comparison = useComparison();
  const { project, project_data, selected, selected_views, new_commit, ref_commit, new_batch, ref_batch, references, compared, together_mode, sides } = comparison;
  const setReferencesTogether = usePrefsStore(state => state.setReferencesTogether);
  const adding = useAddMenu(state => state.open);
  const setAdding = useAddMenu(state => state.setOpen);
  // the row dragged (its key: 'new' or a reference's index), where it would go: {key, kind: swap|before|after}
  const [dragging, setDragging] = useState(null);
  const [drop, setDrop] = useState(null);
  const update = attribute => e => {
    const value = (e?.target && e.target.value !== undefined) ? e.target.value : e;
    // typing filters shouldn't add browser history entries
    updateSelected({ [attribute]: value }, { replace: attribute.startsWith('filter') });
  };
  const show_refs = shows_reference_bar(selected_views);
  const [new_side, ref_side] = compared;
  const several = references.length > 1;
  const reference_branch = reference_branch_of(project_data);
  usePrefetchNeighbors(references, selected.ref_index, show_refs && several && !!ref_commit?.is_loaded);
  // the link to the page, as it pastes in chats: its name, the commit, the runs
  const title_parts = useCommitTitleParts();
  const link = { text: commit_title(title_parts), details: [title_parts.message, runs_summary(runs_status(title_parts.batch))].filter(Boolean).join(' · ') };
  // One refresh for the page: the commits of all the results compared
  const refreshCommit = useRefreshCommit();
  const refreshAll = () => {
    const commits = [
      [selected.new_project ?? project, new_commit?.id],
      ...references.map(reference => [reference.project ?? project, (reference.is_shown ? ref_commit : reference.commit)?.id ?? reference.commit_id]),
    ].filter(([, id]) => !!id);
    for (const key of new Set(commits.map(commit => JSON.stringify(commit))))
      refreshCommit(...JSON.parse(key));
  };
  // e.g. the latest commit of the reference branch, compared to itself
  const same_as_new = !!new_commit?.id && new_commit.id === ref_commit?.id
    && (selected.new_project ?? project) === (selected.ref_project ?? project)
    && new_batch?.label === ref_batch?.label
    && (selected.filter_batch_new ?? '') === (selected.filter_batch_ref ?? '');
  const fields = milestone_fields(references.filter(r => r.milestone).map(r => r.milestone));

  // the actions need the commits' ids, e.g. the default reference's
  const resolved = resolved_selection(comparison);
  // r / shift r: the reference compared. When a reference is the anchor, it's the one: the anchor follows.
  const show = index => updateSelected(show_reference(resolved, (index + references.length) % references.length));
  const select = index => updateSelected(show_reference(resolved, index));
  // Who is shown and which is the anchor: the page's sides. The anchor is 'new' or a reference's index, null when
  // one reference is shown: there is nothing to choose, the page compares new with it.
  const anchor_side = anchor_of(sides);
  const anchor = anchor_side ? (anchor_side.is_new ? 'new' : anchor_side.index) : null;
  const side_of = index => sides.find(side => !side.is_new && side.index === index);
  const setAnchor = key => updateSelected(set_base(resolved, key));
  const anchor_button = (key, name) => anchor !== null && <AnchorButton name={name} is_anchor={anchor === key} onClick={() => setAnchor(key)}/>;
  // in "one at a time", checking a reference shows them together again
  const toggleShown = index => together_mode === 'all' ? updateSelected(toggle_together(resolved, index)) : setTogetherMode('all');
  // how the new runs found their run in each reference shown, once its runs are there
  const counts = useMemo(
    () => new Map(sides.filter(side => !side.is_new && !side.loading && (!side.is_compared || ref_commit?.is_loaded))
      .map(side => [side.index, match_counts(side, new_batch, ref_batch)])),
    [sides, new_batch, ref_batch, ref_commit?.is_loaded],
  );
  const can_swap = index => !!references[index]?.commit_id && !!resolved.new_commit_id;
  const setTogetherMode = mode => {
    updateSelected(set_together_mode(resolved, mode));
    setReferencesTogether(mode === 'all');
  };
  const remove = index => removeReference(resolved, index, references[index].display_label);
  const can_move = (index, by) => index + by >= 0 && index + by < references.length;
  const move = (index, by) => can_move(index, by) && updateSelected(move_reference(resolved, index, index + by));
  // copy: add it even if it's compared already, e.g. to change its batch or filter
  const add = ({ copy = false, ...side }) => {
    setAdding(false);
    updateSelected(add_reference(resolved, side, { copy }));
  };
  const addBranch = async branch => {
    try {
      const commit = await queryClient.fetchQuery(commitQuery({ project, branch }));
      queryClient.setQueryData(commitQuery({ project, id: commit.id }).queryKey, commit);
      add({ project, commit_id: commit.id });
    } catch (error) {
      toaster.show({ message: `Could not find the latest commit on ${branch}: ${errorMessage(error)}`, intent: 'danger' });
    }
  };
  const add_actions = {
    add,
    addBranch,
    // a milestone already compared: a copy of it, to change its batch or filter
    addMilestone: milestone => {
      if (!milestone.commit && milestone.branch) return addBranch(milestone.branch);
      const index = references.findIndex(r => is_milestone_side(milestone, r));
      if (index >= 0) return add_actions.duplicate(index);
      add({ project: results_project(milestone), commit_id: milestone.commit, batch: milestone.batch || 'default', filter: milestone.filter ?? '' });
    },
    duplicate: index => {
      setAdding(false);
      updateSelected(duplicate_reference(resolved, index, references[index].display_label));
    },
  };

  // What the rows' pickers need (HeaderPickers.jsx): where each row's results are, and how to change them
  const strip = branch => branch ? branch.replace(/^origin\//, '') : branch;
  const new_changes = ({ project: commit_project, commit_id, batch }) => ({ new_project: commit_project, new_commit_id: commit_id, ...(batch ? { selected_batch_new: batch } : {}) });
  // the new row's other row: the reference compared
  const ref_key = show_refs && references.length ? (selected.ref_index ?? 0) : null;
  const picker_rows = [
    {
      key: 'new', label: new_side.label, color: new_side.color.css,
      project: selected.new_project ?? project, commit_id: new_commit?.id ?? selected.new_commit_id, branch: strip(new_commit?.branch), author: new_commit?.committer_name,
      batch: new_batch?.label ?? selected.selected_batch_new,
      other: ref_key,
      pick: side => updateSelected(new_changes(side)),
      // what new showed goes in the reference compared, under its default name
      pickKeeping: ref_key === null || !resolved.new_commit_id ? undefined : side => updateSelected({
        ...update_reference(resolved, ref_key, {
          project: selected.new_project ?? project,
          commit_id: resolved.new_commit_id,
          batch: new_batch?.label ?? selected.selected_batch_new ?? 'default',
          filter: selected.filter_batch_new ?? '',
          label: '',
        }),
        ...new_changes(side),
      }),
    },
    ...references.map((reference, index) => {
      const commit = reference.is_shown ? ref_commit : reference.commit;
      return {
        key: index, label: reference.is_shown ? ref_side.label : reference.display_label, color: reference.is_shown ? ref_side.color.css : reference.color.css,
        project: reference.project ?? project, commit_id: commit?.id ?? reference.commit_id, branch: strip(commit?.branch), author: commit?.committer_name,
        batch: reference.batch || 'default',
        other: 'new',
        pick: ({ project: commit_project, commit_id, batch }) => updateSelected(update_reference(resolved, index, { project: commit_project, commit_id, ...(batch ? { batch } : {}) })),
      };
    }),
  ];
  const picker_row = key => {
    const row = picker_rows.find(row => row.key === key);
    return { ...row, rows: picker_rows, other_row: row.other === null ? null : picker_rows.find(other => other.key === row.other) ?? null };
  };

  // r / shift r: the next / previous reference
  useEffect(() => {
    if (!show_refs || !several) return;
    const onKeyDown = event => {
      // without a key: Chrome, when people pick a suggestion of an <input list>
      if (event.key?.toLowerCase() !== 'r' || event.ctrlKey || event.metaKey || event.altKey || event.defaultPrevented || event.repeat) return;
      if (is_typing(event.target)) return;
      event.preventDefault();
      show(selected.ref_index + (event.shiftKey ? -1 : 1));
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  });

  // Rows are dragged by their name. Dropped on the new results' row, or the new results on a reference's: they swap.
  // Dropped on another reference's row: it goes before it, or after it, by the half of the row.
  const target_index = ({ key, kind }) => {
    const to = kind === 'after' ? key + 1 : key;
    return to > dragging ? to - 1 : to;
  };
  const handle = key => show_refs ? {
    draggable: true,
    onDragStart: event => {
      event.dataTransfer.effectAllowed = 'move';
      event.dataTransfer.setData('text/plain', String(key));
      const row = event.currentTarget.closest('.qa-row');
      if (row) event.dataTransfer.setDragImage?.(row, 20, ledger_row_height / 2);
      setDragging(key);
    },
    onDragEnd: () => {
      setDragging(null);
      setDrop(null);
    },
  } : {};
  const row_props = key => ({
    onDragOver: event => {
      if (dragging === null || dragging === key) return;
      const swapping = dragging === 'new' || key === 'new';
      if (swapping && !can_swap(key === 'new' ? dragging : key)) return;
      let kind = 'swap';
      if (!swapping) {
        const box = event.currentTarget.getBoundingClientRect();
        kind = box.height && event.clientY > box.top + box.height / 2 ? 'after' : 'before';
        // where it already is
        if (target_index({ key, kind }) === dragging) return setDrop(null);
      }
      event.preventDefault();
      if (drop?.key !== key || drop?.kind !== kind) setDrop({ key, kind });
    },
    onDrop: event => {
      event.preventDefault();
      if (dragging !== null && drop) {
        if (drop.kind === 'swap') updateSelected(swap_with_top(resolved, drop.key === 'new' ? dragging : drop.key));
        else updateSelected(move_reference(resolved, dragging, target_index(drop)));
      }
      setDragging(null);
      setDrop(null);
    },
  });
  const row_class = key => [dragging === key && 'is-dragged', drop?.key === key && dragging !== key && `drop-${drop.kind}`].filter(Boolean).join(' ');
  const row = (key, actions) => ({
    className: row_class(key),
    props: { ...row_props(key), onKeyDown: actions ? row_keys(actions) : undefined },
  });

  const add_button = <PopoverNext
    content={<AddReferencePanel actions={add_actions}/>}
    isOpen={adding}
    onInteraction={setAdding}
    placement="bottom-end"
  >
    <Tooltip content="Compare with another reference too: a branch, a milestone, a commit" hoverOpenDelay={300}>
      <Button size="small" variant="outlined" icon="plus" text="Reference" aria-label="Compare with another reference"/>
    </Tooltip>
  </PopoverNext>;

  const swap_button = <Tooltip content={`Swap ${compared[0].label} and ${compared[1].label}`} hoverOpenDelay={300}>
    <Button className="qa-swap" size="small" variant="outlined" icon="swap-vertical" aria-label={`Swap ${compared[0].label} and ${compared[1].label}`} onClick={() => updateSelected(switch_new_and_reference(selected))}/>
  </Tooltip>;
  // the page's link and refresh: once, at the end of the new results' row
  const page_actions = <span className="qa-row-end has-actions">
    <CopyLinkButton size="small" {...link}/>
    <Tooltip content={several ? 'Reload the results compared: new and the references' : 'Reload the results compared: new and the reference'} hoverOpenDelay={300}>
      <Button size="small" variant="minimal" icon="refresh" className={Classes.TEXT_MUTED} aria-label="Reload the results compared" disabled={!new_commit?.is_loaded} onClick={refreshAll}/>
    </Tooltip>
  </span>;
  const scrolling = scrolls(references);
  const new_label = new_side.label;
  const reference_rows = references.map((reference, index) => {
    // "+ Reference" is at the end of the last row, or in the footer
    const add_here = !scrolling && index === references.length - 1 ? add_button : null;
    const actions = {
      remove: several ? () => remove(index) : undefined,
      move: by => move(index, by),
    };
    if (!reference.is_shown) return <PickerRow key={index} value={picker_row(index)}><OtherReference
      reference={reference}
      new_label={new_label}
      fields={fields}
      together_mode={together_mode}
      shown={!!side_of(index)}
      anchor_button={anchor_button(index, reference.display_label)}
      row={row(index, actions)}
      handle={handle(index)}
      add_button={add_here}

      match={<MatchTag counts={counts.get(index)} name={reference.display_label} new_label={new_label} onClick={() => select(index)}/>}
      actions={{
        ...actions,
        select: () => select(index),
        setBase: () => setAnchor(index),
        setBatch: event => updateSelected(update_reference(resolved, index, { batch: event?.target?.value ?? event })),
        setFilter: filter => updateSelected(update_reference(resolved, index, { filter }), { replace: true }),
        canMove: by => can_move(index, by),
        rename: label => updateSelected(rename_reference(resolved, index, label)),
        toggle: () => toggleShown(index),
        toggleMode: () => setTogetherMode(together_mode === 'all' ? 'one' : 'all'),
        duplicate: () => updateSelected(duplicate_reference(resolved, index, reference.display_label)),
        swap: can_swap(index) ? () => updateSelected(swap_with_top(resolved, index)) : undefined,
      }}
    /></PickerRow>;
    const { className, props } = row(index, actions);
    const row_kind = anchor === index ? 'is-base' : several ? 'is-selected' : '';
    return <div key={index} className={`qa-row is-compared ${row_kind} ${className}`} style={{ '--side-color': ref_side.color.css }} data-index={index} tabIndex={-1} {...props}>
      <PickerRow value={picker_row(index)}><CommitNavbar
        update={update}
        commit={ref_commit}
        batch={ref_batch}
        filter={selected.filter_batch_ref}
        project={project}
        project_data={project_data}
        selected={selected}
        type="ref"
        same_as_new={same_as_new && reference.origin?.kind !== 'same-runs'}
        references={references}
        side={ref_side}
        handle={handle(index)}
        slot={several
          // locked while it's the anchor; with new as the anchor, unchecking it hands its place to another shown
          ? <><ShownCheckbox name={ref_side.label} checked locked={together_mode !== 'all' || handover_of(resolved) === null} onChange={() => toggleShown(index)}/>{anchor_button(index, ref_side.label)}</>
          : <span aria-hidden>vs</span>}
        badge={anchor === index && <AnchorBadge/>}
        match={<MatchTag counts={counts.get(index)} name={ref_side.label} new_label={new_label}/>}
        context={reference.origin?.kind === 'error' ? undefined : why_text(reference, ref_commit, new_label, fields)}
        who={who_of(reference, ref_commit, fields)}
        extra={<span className="qa-row-end">{add_here}</span>}
      /></PickerRow>
    </div>;
  });

  return <Ledger className="qa-comparison-header" role="region" aria-label="What we compare">
    <div className={`qa-row ${anchor === 'new' ? 'is-base' : ''} ${row_class('new')}`} style={{ '--side-color': new_side.color.css }} {...row_props('new')}>
      <PickerRow value={picker_row('new')}><CommitNavbar
        update={update}
        commit={new_commit}
        batch={new_batch}
        filter={selected.filter_batch_new}
        project={project}
        project_data={project_data}
        selected={selected}
        type="new"
        side={new_side}
        handle={handle('new')}
        // the new results are always shown: no checkbox, the swap button is always there instead
        slot={show_refs && <>{swap_button}{several && anchor_button('new', new_label)}</>}
        badge={anchor === 'new' && <AnchorBadge/>}
        context={<NewContext commit={new_commit} reference_branch={reference_branch}/>}
        who={!is_placeholder_commit(new_commit?.id) && <WhoWhen commit={new_commit}/>}
        extra={page_actions}
      /></PickerRow>
    </div>
    {show_refs && (scrolling
      ? <ScrollingReferences references={references} ref_index={selected.ref_index} add_button={add_button}>{reference_rows}</ScrollingReferences>
      : reference_rows)}
  </Ledger>;
};

// For the tests: what the header says about a reference
export { why_text };
