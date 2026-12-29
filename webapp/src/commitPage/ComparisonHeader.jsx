// The commit page's header: what we compare, one row per side, like a chart's legend.
//
//   ⇅  ● new      [Denoise: lower the threshold               ▾]  D Dana, 2 hr. ago  7e3b91c  [CI 1 failed of 47 ▾]  [⌕ Filter]  ☆ …  | 🔗 ⟳
//   vs ● develop  [Latest on develop · Merge "AWB: faster"     ▾]  N Noa, 5 hr. ago   a3f9c21  [CI 48/48 ✓       ▾]  [⌕ Filter]  ☆ …  + Reference
//
// - Every row has the same columns, aligned: the side's name, why it's there (src/comparison/provenance.js) and its
//   commit's message, who and when, the commit's id, its batch, its filter, its actions. References are called by what
//   isn't like the new results: "develop", "develop · Sep 2", "nightly" (src/comparison/names.js).
// - What a row shows is in outlined fields: the commit, the batch, the filter. The rest is quiet: text, icons.
// - One way to show other results in a row: its commit's field opens a picker (HeaderPickers.jsx), with the commits, the
//   recent batches and the milestones. "+ Reference" opens the same one. The ⋯ menu is for what's done to the row.
// - Narrower headers drop what matters least first: the author's name (their avatar stays), then the id and the date.
// - The page's link and refresh (all the results compared) are once, at the end of the first row.
// - In narrow headers the filter gives its room to the messages first: narrower, then an icon that opens on focus.
// - With several references, each row's checkbox says if it's shown: in the image viewers, the metrics and the
//   settings alike. One row is the baseline, highlighted: what the other results are compared to, images and
//   metrics. By default the reference compared (r / shift r: the next / previous), or the new results (each row's
//   baseline button, ?base=new). The new results are always shown. Who is shown and which is the baseline come from
//   useComparison().sides (src/comparison/sides.js): with one reference shown there is no baseline to choose.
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
import { Button, Classes, Icon, InputGroup, Menu, MenuDivider, MenuItem, Navbar, PopoverNext, Tag, Tooltip } from "@blueprintjs/core";
import { DateTime } from "luxon";

import { CommitNavbar } from "./CommitNavbar";
import { CommitId, CopyCommitItems } from "../components/CommitId";
import { SideLabel, reference_hint } from "../components/SideLabel";
import { CommitAvatar } from "../components/avatars";
import { CopyLinkButton } from "../components/CopyLinkButton";
import { link_with_layers } from "../viewers/images/layerChoices";
import { removeReference, usePrefetchNeighbors } from "./AddReference";
import { AddReferencePick, PickerRow, ResultsPick, add_batch, batches_shown, focus_after_menu, openAddReference, usePickerFromMenu, usePickerRow } from "./HeaderPickers";
import { is_typing } from "../components/HelpSheet";
import { SelectBatchesNav } from "../components/tuning/SelectBatches";
import {
  ledger_footer_height, ledger_padding, ledger_row_height, references_height, scrolls,
  shows_reference_bar, useLedgerStore,
} from "../components/layout";
import { sider_width } from "../sider/parts";
import { useComparison } from "../comparison/useComparison";
import { useRefreshCommit } from "../hooks/commits";
import { useUrlText } from "../hooks/useUrlText";
import { usePrefsStore } from "../stores/prefs";
import { usePageCommands } from "../palette/pageCommands";
import { copyLink } from "../utils/clipboard";
import { add_reference, duplicate_reference, is_default_name, move_reference, rename_reference, resolved_selection, set_base, set_together_mode, handover_of, show_reference, swap_with_top, switch_new_and_reference, toggle_together, update_reference } from "../comparison/references";
import { latest_index, latest_selection, updateSelected } from "../routing/selection";
import { is_milestone_side, milestone_selection_changes, owner_name } from "../milestones/api";
import { available_batch } from "../selectors/batches";
import { same_inputs_text, usePickedReference } from "../comparison/sameInputs";
import { baseline_of, match_counts, match_summary } from "../comparison/sides";
import { ref as public_ref } from "../publicIds";
import { toaster } from "../toaster";
import { changeWithUndo } from "../routing/selectionUndo";
import { reference_branch_of } from "../defaults";
import { useCommitTitleParts, commit_title, runs_status, runs_summary } from "../routing/pageTitle";
import { formatDateTime, time_ago } from '../utils/dates';
import { is_placeholder_commit, placeholder_hint } from "../utils/commits";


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
  /* slot, name, context (why, message), who and when, commit id, batch, filter, actions.
     The batches are as wide as the longest name shown: the messages, that open the picker and are cut anyway, give them
     their room, down to a width that depends on the header's */
  grid-template-columns: max-content max-content minmax(max(0px, 20% - 65px), 1fr) max-content max-content minmax(110px, max-content) max-content max-content;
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
    min-width: 30px;
    display: flex;
    align-items: center;
    justify-content: center;
    gap: 5px;
    color: var(--qa-text-muted);
    font-size: 12px;
  }
  .qa-row-label {
    display: flex;
    min-width: 60px;
  }
  .qa-row-label[draggable="true"] {
    cursor: grab;
  }
  .qa-row-label > * {
    margin-right: 0 !important;
  }
  /* at the end: the ids line up, also under rows without a branch */
  .qa-row-sha {
    display: flex;
    align-items: center;
    justify-content: flex-end;
    gap: 6px;
  }
  .qa-copy-branch {
    min-width: 20px;
    min-height: 20px;
    padding: 0 4px;
    cursor: copy;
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
    /* whole before the message, unless it's long */
    flex: none;
    max-width: 60%;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  /* a long branch leaves room for the message */
  .qa-row-context .qa-first-branch {
    max-width: 50%;
  }
  /* on the row's tint, muted text needs more contrast */
  .qa-row.is-base {
    --qa-text-muted: color-mix(in srgb, var(--qa-text) 78%, var(--qa-ledger-bg));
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
  /* who and when: text, not a button. What opens something in a row looks like a field, or is in its actions */
  .qa-who {
    display: inline-flex;
    align-items: center;
    gap: 5px;
  }
  /* the row's field, that opens its picker (HeaderPickers.jsx), and its batch: outlined, what the row shows. The field is
     as wide as its column: the rows' fields line up */
  .qa-pick {
    all: unset;
    box-sizing: border-box;
    display: inline-flex;
    flex: 1 1 auto;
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
  .qa-pick, .qa-row-batch .bp6-button {
    height: 24px;
    box-shadow: inset 0 0 0 1px color-mix(in srgb, var(--qa-text) 18%, transparent);
  }
  .qa-pick:hover, .qa-pick.is-open {
    background: color-mix(in srgb, var(--qa-text) 7%, transparent);
    box-shadow: inset 0 0 0 1px color-mix(in srgb, var(--qa-text) 30%, transparent);
  }
  .qa-pick-caret {
    flex: none;
    margin-left: auto;
    padding-left: 4px;
    color: var(--qa-text-muted);
    opacity: .75;
    transition: opacity .1s;
  }
  .qa-pick:hover .qa-pick-caret, .qa-pick.is-open .qa-pick-caret, .qa-pick:focus-visible .qa-pick-caret {
    opacity: 1;
  }
  .qa-pick:hover .qa-text, .qa-pick.is-open .qa-text {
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
  /* a name is cut, in its middle, when there's no room left or it's really long. Never how its runs did */
  .qa-row-batch .qa-batch-name {
    max-width: 440px;
  }
  .qa-match-short {
    display: none;
  }
  .qa-ran-on {
    display: inline-flex;
    flex: none;
    gap: 4px;
    margin-left: 4px;
  }
  .qa-ran-on-name {
    display: inline-block;
    max-width: 160px;
    overflow: hidden;
    text-overflow: ellipsis;
    vertical-align: bottom;
  }
  .qa-match-short::before {
    content: "≠";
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
    opacity: .75;
  }
  /* makes the row the baseline. Faint on the other rows, filled with the row's color on the baseline */
  .qa-baseline {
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
  .qa-baseline:hover {
    color: var(--side-color);
    box-shadow: inset 0 0 0 1px var(--side-color);
  }
  .qa-baseline:focus-visible {
    outline: 2px solid var(--side-color);
    outline-offset: 1px;
  }
  .qa-baseline[aria-pressed="true"] {
    cursor: default;
    color: #fff;
    background: var(--side-color);
    box-shadow: none;
  }
  .qa-row.is-base {
    background: color-mix(in srgb, var(--side-color) 9%, var(--qa-ledger-bg));
    box-shadow: inset 3px 0 0 var(--side-color);
  }
  /* new is the baseline: the row it's compared with. Not tinted: one row is */
  .qa-row.is-versus {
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
    /* how the batch's runs matched is in the tag's tooltip: its name needs the room */
    .qa-match-text {
      position: absolute;
      width: 1px;
      height: 1px;
      overflow: hidden;
      clip-path: inset(50%);
    }
    .qa-match-short {
      display: inline;
    }
  }
  @container commit-header (max-width: 1250px) {
    .qa-row-filter .bp6-input-group {
      width: 110px;
    }
    .qa-row-filter.is-filtering .bp6-input-group, .qa-row-filter .bp6-input-group:focus-within {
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
  @container commit-header (max-width: 1400px) {
    .qa-ran-on-name {
      max-width: 90px;
    }
  }
  @container commit-header (max-width: 1250px) {
    .qa-hide-medium {
      display: none;
    }
    /* its icon and the version stay */
    .qa-ran-on-name {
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
  /* phones, and laptops zoomed to 200%: the rows keep their name, commit, how their runs did, filter and menus. The author, id, milestone, link,
     reload and "+" buttons go away (the menus have the rest, ⋯ saves milestones), names are cut, and the batch fades out at its end
     rather than going under the buttons. The columns' cells stay, empty: the next cells keep their columns */
  @media (max-width: 760px) {
    && {
      grid-template-columns: minmax(24px, max-content) fit-content(94px) minmax(0, 1fr) 0 0 max-content max-content max-content;
      column-gap: 4px;
    }
    .qa-row-who {
      overflow: hidden;
      visibility: hidden;
    }
    /* the batch: how its runs did, and the caret that opens the others. References with another batch than the CI's are
       named after it */
    .qa-row-batch .qa-batch-name {
      position: absolute;
      width: 1px;
      height: 1px;
      clip-path: inset(50%);
    }
    /* room for what the commit is: its branch or why it's there, else its message. The baseline button says it's the baseline */
    .qa-row-label .qa-badge {
      display: none;
    }
    .qa-row-batch .qa-count-text {
      position: absolute;
      width: 1px;
      height: 1px;
      overflow: hidden;
      clip-path: inset(50%);
    }
    .qa-row-context b, .qa-row-context .qa-first-branch {
      max-width: 100%;
      flex: 0 1 auto;
      min-width: 0;
    }
    .qa-row-context b ~ .qa-sep, .qa-row-context b ~ .qa-text {
      display: none;
    }
    .qa-row-slot {
      min-width: 24px;
    }
    .qa-row-label {
      min-width: 0;
      overflow: hidden;
    }
    .qa-row-label > *, .qa-row-label .commit-header-side {
      min-width: 0;
      max-width: 100%;
    }
    /* room for "main · Sep 24" */
    .qa-row-label .commit-header-side {
      gap: 4px;
      padding: 0 5px;
      font-size: 11px;
      letter-spacing: 0;
    }
    .qa-row-label .qa-side-edit {
      display: none;
    }
    .qa-row-batch {
      overflow: hidden;
    }
    .qa-row-batch .bp6-button {
      box-shadow: none;
      padding: 0 2px;
      gap: 2px;
    }
    /* (hidden, not gone: "+ Reference"'s picker, that the ⋯ menus open here, is placed from it) */
    .qa-row-end, .qa-row-end.has-actions {
      width: 0;
      margin: 0;
      border: 0;
      overflow: hidden;
      visibility: hidden;
    }
    .qa-row-milestone, .qa-runs-total, .qa-runs-left, .qa-row-batch .qa-match, .qa-ran-on {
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
const Sep = () => <span className="qa-sep">·</span>;
// after a commit's message
// "Noa, 5 hr. ago", the date in full in the tooltip
const WhoWhen = ({ commit }) => {
  const name = commit?.committer_name;
  const when = time_ago(commit?.authored_datetime, 'short');
  if (!name && !when) return null;
  const date = when && formatDateTime(DateTime.fromISO(commit.authored_datetime, { zone: 'utc' }).toLocal());
  return <span className="qa-who" title={[name, date].filter(Boolean).join(', ')}>
    {/* its title is the name too: it would be read twice */}
    {!!name && <span aria-hidden><CommitAvatar size="18px" commit={commit} alt=""/></span>}
    <span>
      {!!name && <span className="qa-who-name">{name}{when ? ',' : ''}</span>}{' '}
      {!!when && <span className="qa-hide-narrow">{when}</span>}
    </span>
  </span>;
};
const Message = ({ commit }) => commit?.message
  ? <span className="qa-text qa-main" title={commit.message}>{commit.message.split('\n')[0]}</span>
  : null;

// What we say about the new commit: its branch unless it's the reference branch (people know their work by it, like
// "Latest on main" below), its message.
// The placeholder commit of runs outside git has none of those: whose runs they are (normalize_commit)
// Without a message (it loads, or can't), nothing: the row says why (CommitNavbar.jsx)
const FirstBranch = ({ branch }) => branch ? <><b className="qa-first-branch" title={branch}>{branch.replace(/^origin\//, '')}</b><Sep/></> : null;
const new_text = commit => {
  if (!commit?.message) return undefined;
  if (is_placeholder_commit(commit.id)) return <span className="qa-text qa-main" title={placeholder_hint}>{commit.message}</span>;
  return <>
    <FirstBranch branch={commit.branch}/>
    <Message commit={commit}/>
  </>;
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
  // a commit picked in the lists shows as its milestone, when it has one: which commit that is
  const title = [notes, commit?.message && `Commit: ${commit.message}`, commit?.branch && `Branch: ${commit.branch}`].filter(Boolean).join('\n\n');
  return <>
    <Icon icon={milestone.shared ? 'crown' : 'star'} size={12} style={{ color: 'var(--qa-export-settings)', marginRight: 6, flex: 'none' }} title={milestone.shared ? 'A milestone shared with the project' : 'A milestone'}/>
    {fields?.group && !!milestone.group && <><span className="qa-optional">{milestone.group}</span><Sep/></>}
    {text ? <span className={`qa-text ${notes ? 'qa-main' : ''}`} title={title}>{text}</span> : <b>Milestone</b>}
  </>;
};
// ...and who saved it, when
const MilestoneSaved = ({ milestone, fields }) => {
  const owner = fields?.owner ? owner_name(milestone) : null;
  const saved = time_ago(milestone.created_at, 'short');
  return owner || saved ? <span className="qa-hide-narrow">saved {owner ? `by ${owner} ` : ''}{saved}</span> : null;
};

// Why a reference is there, in words, then its commit
// reference: from useComparison().references. fields: see milestone_fields
// picked: { shared, total }, when the page took it for its inputs
const why_text = (reference, commit, new_label, fields, picked) => {
  const origin = reference?.origin;
  if (reference?.milestone) return <MilestoneContext milestone={reference.milestone} commit={commit} fields={fields}/>;
  // why, then the commit's message
  const then = why => <><b>{why}</b><Sep/><Message commit={commit}/></>;
  if (picked && !['loading', 'error', 'experiment'].includes(origin?.kind)) return then(`Picked for you: ${same_inputs_text(picked)}`);
  switch (origin?.kind) {
    case 'loading': return <span className={Classes.SKELETON}>Latest on the reference branch</span>;
    case 'error': return <><Tag minimal intent="danger" icon="error" style={{ marginRight: 6 }}>Error</Tag><span className="qa-text" title={String(reference.error ?? '')}>Could not load this commit{reference.error ? `: ${reference.error}` : ''}</span></>;
    case 'latest': return then(`Latest on ${origin.branch}`);
    case 'behind': return then(`Older on ${origin.branch}`);
    case 'on-branch': return then(`On ${origin.branch}`);
    case 'experiment': return then("Previous runs");
    case 'earlier': return then('Earlier on this branch');
    case 'later': return then('Later on this branch');
    case 'same-commit': return <><b>Same commit as {new_label}</b><span className="qa-text">, another batch or filter</span></>;
    case 'same-runs': return <><b>The same runs as {new_label}</b><span className="qa-text">: nothing to compare</span></>;
    default: return commit?.message
      ? <><FirstBranch branch={commit.branch}/><Message commit={commit}/></>
      : undefined;
  }
};
// The new commit, with another batch or filter: new's row says its author, id and branch already
const is_new_commit = reference => ['same-commit', 'same-runs'].includes(reference?.origin?.kind);
// Who and when, next to it: the commit's author, or who saved the milestone
const who_of = (reference, commit, fields) => {
  if (reference?.milestone) return <MilestoneSaved milestone={reference.milestone} fields={fields}/>;
  if (['loading', 'error'].includes(reference?.origin?.kind) || is_new_commit(reference)) return null;
  return <WhoWhen commit={commit}/>;
};

// Rows move, go away, or change kind (another component shows them): the focus follows what was focused.
// focusAfter(key, selector): focuses the row's name, or something else in it, once the page shows the change (its URL has it).
// Not later: when nothing changes, e.g. adding a reference that's there already, the next change isn't this one, it may be
// people typing in a filter.
const useRowFocus = () => {
  const header = useRef(null);
  const pending_focus = useRef(null);
  useEffect(() => {
    const pending = pending_focus.current;
    if (!pending || pending.before === window.location.href) return;
    pending_focus.current = null;
    if (Date.now() > pending.until) return;
    header.current?.querySelector(`[data-index="${pending.key}"] ${pending.selector}`)?.focus({ preventScroll: true });
  });
  // The one people act on, for changes that keep the rows where they are, e.g. r: the row may be another component then
  const keepFocus = () => {
    const row = document.activeElement?.closest('[data-index]');
    if (!row || !header.current?.contains(row)) return;
    focusAfter(row.dataset.index, ['.qa-shown', '.qa-baseline', '.qa-pick'].find(part => document.activeElement.matches(part)));
  };
  const focusAfter = (key, selector = '.qa-row-label [role="button"]') => { pending_focus.current = { key, selector, before: window.location.href, until: Date.now() + 1000 }; };
  return { header, focusAfter, keepFocus };
};

// Keyboard on a row (not while typing): F2 renames it, Delete removes it, Alt+↑ / Alt+↓ move it
const row_keys = actions => event => {
  // (React also gives us the keys of what the row opened: its picker, its menu)
  if (is_typing(event.target) || event.defaultPrevented || !event.currentTarget.contains(event.target)) return;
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
// `locked`: always shown (the reference compared while it's the baseline, or the last one shown): checked, and it says
// why instead of changing
const ShownCheckbox = ({ name, checked, locked = false, onChange }) => <Tooltip
  content={locked
    ? 'Always shown: the baseline, or the last reference shown'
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

// Makes a row the baseline, filled on the row that is
// judged: with new as the baseline, the reference that "improved" and "regressed" are about
const BaselineButton = ({ name, is_baseline, judged, onClick }) => <Tooltip
  content={<div style={{ maxWidth: 320 }}>{is_baseline
    ? <span><b>{name}</b> is the baseline: what the other results are compared to, images and metrics. <kbd>r</kbd>: the next reference</span>
    : <span>Make <b>{name}</b> the baseline: what the other results are compared to. <kbd>r</kbd>: the next reference</span>}
    {!!judged && <div>What improved or got worse is still {name} vs <b>{judged}</b>.</div>}
  </div>}
  hoverOpenDelay={300}
>
  <button type="button" className="qa-baseline" aria-pressed={is_baseline} aria-label={is_baseline ? `${name} is the baseline` : `Make ${name} the baseline`} onClick={is_baseline ? undefined : onClick}>
    <Icon icon="alignment-bottom" size={11}/>
  </button>
</Tooltip>;

// After the name of the baseline's row
const BaselineBadge = () => <span className="qa-badge is-base">baseline</span>;
// New is the baseline of several references: the page's summary, the cards' changes and the viewers of two results are about one of them
const ComparedBadge = ({ name, new_label }) => <Tooltip hoverOpenDelay={300} content={<div style={{ maxWidth: 320 }}>
  What improved or got worse on this page is <b>{new_label}</b> vs <b>{name}</b>. <kbd>r</kbd>: the next reference
</div>}>
  <span className="qa-badge is-versus">{new_label} vs this</span>
</Tooltip>;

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
    <Tag minimal intent="warning" interactive={!!onClick} onClick={onClick} className="qa-match" style={{ marginLeft: 4, flex: 'none' }}><span className="qa-match-text">{text}</span><span className="qa-match-short" aria-hidden/></Tag>
  </Tooltip>;
};

// A reference that isn't the one compared: what it is, its batch and filter, and actions
const OtherReference = ({ reference, new_label, fields, actions, together_mode, shown, baseline_button, row, handle, add_button, match, page_project }) => {
  const batch_label = reference.commit?.batches ? available_batch(reference.commit, reference.batch) : reference.batch;
  // users named it; else what we call it
  const label = reference.label && !is_default_name(reference.label) ? reference.label : '';
  // phones, without "+ Reference": its picker, once the menu has closed
  const menu_picker = usePickerFromMenu();
  const picker_row = usePickerRow();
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
    role="group"
    aria-label={`Reference ${reference.display_label}${hidden ? ', hidden' : ''}`}
    {...row.props}
  >
    <span className="qa-row-slot">
      <ShownCheckbox name={reference.display_label} checked={shown} onChange={actions.toggle}/>
      {baseline_button}
    </span>
    <span className="qa-row-label qa-side-label-wrap" {...handle}>
      <SideLabel className="commit-header-side" color={reference.color.css} label={label} fallback={reference.default_label} id={reference.id} pending={reference.name_pending} onRename={actions.rename} tooltip={reference_hint(reference, reference.display_label, page_project)}/>
      {hidden && <span className="qa-badge" title="Hidden from the image viewers and the metrics, still on the page: check its box to show it">hidden</span>}
    </span>
    <span className="qa-row-context"><ResultsPick>
      {why_text(reference, reference.commit, new_label, fields) ?? <span className="qa-text">{reference.commit_id?.slice(0, 7)}</span>}
    </ResultsPick></span>
    <span className="qa-row-who">{who_of(reference, reference.commit, fields)}</span>
    <CommitId commit={reference.commit} id={is_new_commit(reference) ? null : reference.commit?.id ?? reference.commit_id}/>
    <span className="qa-row-batch">
      <SelectBatchesNav commit={reference.commit} batch={{ label: batch_label || 'default' }} onChange={actions.setBatch} onAdd={add_batch(picker_row)} shown={batches_shown(picker_row)} compact/>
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
        focus_after_menu(node, menu_button.current);
      }} content={<Menu>
        <MenuItem className="qa-phones-only" icon="plus" text="Add another reference…" onClick={() => menu_picker.open('add')}/>
        <MenuItem icon="alignment-bottom" text="Make it the baseline" onClick={actions.setBase}/>
        {/* when a reference is the baseline, it's the one compared: the same as above */}
        {!!actions.select && <MenuItem icon="comparison" text={`Compare ${new_label} with it`} label="r" onClick={actions.select}/>}
        <MenuItem icon="swap-vertical" text={`Swap with ${new_label}`} disabled={!actions.swap} onClick={actions.swap}/>
        <MenuItem icon="duplicate" text="Compare with a copy" label="to change its batch or filter" onClick={actions.duplicate}/>
        <MenuItem icon="edit" text="Rename on this page…" label="F2" onClick={() => {
          setRenameAfterClose(true);
          setMenuOpen(false);
        }}/>
        <MenuItem icon="arrow-up" text="Move up" label="Alt ↑" disabled={!actions.canMove(-1)} onClick={() => actions.move(-1)} shouldDismissPopover={false}/>
        <MenuItem icon="arrow-down" text="Move down" label="Alt ↓" disabled={!actions.canMove(1)} onClick={() => actions.move(1)} shouldDismissPopover={false}/>
        <MenuDivider/>
        <CopyCommitItems commit={reference.commit}/>
        {!!reference.commit?.id && <MenuDivider/>}
        <MenuItem icon={together_mode === 'all' ? 'layers' : 'grid-view'} text={together_mode === 'all' ? 'Show one reference at a time' : 'Show the references together'} onClick={actions.toggleMode}/>
        <MenuItem icon="cross" text="Remove from comparison" label="Del" onClick={actions.remove}/>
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
  // ...and the one just added, at the end
  const count = references.length;
  const previous_count = useRef(count);
  useEffect(() => {
    if (count > previous_count.current) ref.current?.querySelector(`[data-index="${count - 1}"]`)?.scrollIntoView?.({ block: 'nearest' });
    previous_count.current = count;
  }, [count]);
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
  const comparison = useComparison();
  const picked = usePickedReference({ commit_id: comparison.new_commit?.id, batch: comparison.selected_batch_new }, { commit_id: comparison.ref_commit?.id, batch: comparison.selected_batch_ref });
  const { project, project_data, selected, selected_views, new_commit, ref_commit, new_batch, ref_batch, references, compared, together_mode, sides } = comparison;
  const setReferencesTogether = usePrefsStore(state => state.setReferencesTogether);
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
  const { header, focusAfter, keepFocus } = useRowFocus();
  // Changes start from what's selected now, that the page may not show yet: people act twice in a row (latest_selection).
  // changeAt(index, change): of the reference shown at `index`, wherever it is now. Nothing if it's gone.
  const changeAt = (index, change, options) => {
    const latest = latest_selection(resolved), at = latest_index(latest, resolved, index);
    if (at >= 0) updateSelected(change(latest, at), options);
  };
  // r / shift r: the reference compared. When a reference is the baseline, it's the one: the baseline follows.
  const step = by => {
    const latest = latest_selection(resolved), count = latest.references.length;
    keepFocus();
    updateSelected(show_reference(latest, (latest.ref_index + by + count) % count));
  };
  const select = index => changeAt(index, show_reference);
  // Who is shown and which is the baseline: the page's sides. The baseline is 'new' or a reference's index, null when
  // one reference is shown: there is nothing to choose, the page compares new with it.
  const baseline_side = baseline_of(sides);
  const baseline = baseline_side ? (baseline_side.is_new ? 'new' : baseline_side.index) : null;
  const side_of = index => sides.find(side => !side.is_new && side.index === index);
  const setBaseline = key => {
    focusAfter(key, '.qa-baseline');
    if (key === 'new') updateSelected(set_base(latest_selection(resolved), key));
    else changeAt(key, set_base);
  };
  const baseline_button = (key, name) => baseline !== null && <BaselineButton name={name} is_baseline={baseline === key} judged={key === 'new' ? ref_side.label : undefined} onClick={() => setBaseline(key)}/>;
  // in "one at a time", checking a reference shows them together again
  const toggleShown = index => {
    keepFocus();
    if (together_mode === 'all') changeAt(index, toggle_together);
    else setTogetherMode('all');
  };
  // how the new runs found their run in each reference shown, once its runs are there
  const counts = useMemo(
    () => new Map(sides.filter(side => !side.is_new && !side.loading && (!side.is_compared || ref_commit?.is_loaded))
      .map(side => [side.index, match_counts(side, new_batch, ref_batch)])),
    [sides, new_batch, ref_batch, ref_commit?.is_loaded],
  );
  const can_swap = index => !!references[index]?.commit_id && !!resolved.new_commit_id;
  const setTogetherMode = mode => {
    updateSelected(set_together_mode(latest_selection(resolved), mode));
    setReferencesTogether(mode === 'all');
  };
  const remove = index => {
    focusAfter(Math.min(index, references.length - 2));
    return removeReference(resolved, index, references[index].display_label, { onUndo: () => focusAfter(index) });
  };
  // new and a reference trade places. Shown together, the baseline stays, unless it's the one swapped
  const swap = (index, { keep_baseline = together_mode === 'all' } = {}) => {
    const { display_label, is_shown } = references[index];
    return changeWithUndo(
      () => changeAt(index, (latest, at) => at === latest.ref_index
        ? switch_new_and_reference({ ...latest, ref_commit_id: latest.references[at].commit_id })
        : swap_with_top(latest, at, { keep: keep_baseline })),
      `Swapped ${new_side.label} and ${is_shown ? ref_side.label : display_label}`,
      { icon: 'swap-vertical' },
    );
  };
  const can_move = (index, by) => index + by >= 0 && index + by < references.length;
  const move = (index, by) => {
    if (!can_move(index, by)) return;
    focusAfter(index + by);
    changeAt(index, (latest, at) => move_reference(latest, at, at + by));
  };
  // copy: add it even if it's compared already, e.g. to change its batch or filter
  // Shown together, the baseline stays: the changes on the page are vs the same results. One at a time, it's shown.
  const keep = together_mode === 'all';
  const sayItsThere = () => toaster.show({ message: 'It’s a reference already', icon: 'info-sign', timeout: 3000 }, 'add-reference');
  const add = ({ copy = false, milestone: _milestone, ...side }) => {
    // e.g. new's own commit, picked to compare its batches
    if (!copy && side.commit_id === resolved.new_commit_id && (side.project ?? project) === (selected.new_project ?? project)
      && (side.batch || 'default') === (new_batch?.label ?? selected.selected_batch_new ?? 'default') && (side.filter ?? '') === (selected.filter_batch_new ?? '')) {
      toaster.show({ message: `${new_side.label} shows those runs already. The commit’s other batches are in Recent batches.`, icon: 'info-sign' }, 'add-reference');
      return undefined;
    }
    const latest = latest_selection(resolved);
    const changes = add_reference(latest, side, { copy, keep });
    // it was there: its row says nothing new
    if (changes.other_refs.length + 1 === latest.references.length && latest.ref_commit_id !== '') sayItsThere();
    return updateSelected(changes);
  };
  // (names we give aren't in links, a copy's neither: it's named by what people change in it)
  const duplicate = index => changeAt(index, (latest, at) => duplicate_reference(latest, at, { keep }));
  // What the rows' pickers need (HeaderPickers.jsx): where each row's results are, and how to change them
  const strip = branch => branch ? branch.replace(/^origin\//, '') : branch;
  const new_changes = ({ project: commit_project, commit_id, batch, milestone }) => milestone ? milestone_selection_changes(milestone, 'new', selected) : ({ new_project: commit_project, new_commit_id: commit_id, ...(batch ? { selected_batch_new: batch } : {}) });
  const pickReference = (index, { milestone, ...side }) => {
    // a milestone that is a reference already isn't added twice. In the row of the reference compared, it's the one compared
    // now. In the others, the baseline doesn't move: they aren't about it
    const existing = milestone ? references.findIndex(reference => is_milestone_side(milestone, reference)) : -1;
    if (existing >= 0) return existing === index || (keep && index !== selected.ref_index) ? sayItsThere() : select(existing);
    // the name users gave the results it replaces said what those were: a milestone has its own
    const label = milestone && !is_default_name(references[index].label) ? { label: '' } : {};
    return changeAt(index, (latest, at) => update_reference(latest, at, { ...side, ...label }));
  };
  // the new row's other row: the reference compared
  const ref_key = show_refs && references.length ? (selected.ref_index ?? 0) : null;
  const picker_rows = [
    {
      key: 'new', label: new_side.label, color: new_side.color.css,
      project: selected.new_project ?? project, commit_id: new_commit?.id ?? selected.new_commit_id, branch: strip(new_commit?.branch), author: new_commit?.committer_name,
      batch: new_batch?.label ?? selected.selected_batch_new, filter: selected.filter_batch_new ?? '',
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
        batch: reference.batch || 'default', filter: reference.filter ?? '',
        other: 'new',
        // the page isn't about it, only its row changes
        replaces: !reference.is_shown,
        pick: side => pickReference(index, side),
      };
    }),
  ];
  const yaml_milestones = project_data?.data?.qatools_config?.project?.milestones;
  const of_page = {
    rows: picker_rows, page_project: project, new_project: selected.new_project ?? project, new_batch_id: public_ref(new_batch), reference_branch, pickAdding: show_refs ? add : undefined,
    yaml_milestones: (Array.isArray(yaml_milestones) ? yaml_milestones : Object.values(yaml_milestones ?? {})).map(String),
  };
  // "+ Reference": what's picked is added. It starts from the reference branch, the new commit's branch and author are there too
  const adding_row = {
    ...of_page, key: 'add', adds: true, label: 'a new reference', color: 'var(--qa-text-muted)',
    project, branch: reference_branch, author: new_commit?.committer_name, other_row: null,
    pick: side => {
      // "+ Reference" goes to the last row
      focusAfter(references.length, '.qa-add-reference');
      return add(side);
    },
  };
  const picker_row = key => {
    const row = picker_rows.find(row => row.key === key);
    return { ...row, ...of_page, other_row: row.other === null ? null : picker_rows.find(other => other.key === row.other) ?? null };
  };

  // in the command palette
  const can_compare = show_refs && references.length > 0;
  usePageCommands(() => [
    { key: 'copy-link', title: 'Copy a link to this page', icon: 'link', keywords: 'share url', run: () => copyLink({ ...link, url: link_with_layers(project) }, { what: 'the link to this page' }) },
    can_compare && several && { key: 'next-reference', title: 'Compare with the next reference', icon: 'comparison', shortcut: 'r', keywords: 'other', run: () => step(1) },
    can_compare && { key: 'swap', title: `Swap ${compared[0].label} and ${compared[1].label}`, icon: 'swap-vertical', keywords: 'new reference switch exchange', run: () => swap(selected.ref_index ?? 0) },
    can_compare && { key: 'add-reference', title: 'Add a reference', icon: 'add', keywords: 'compare with another commit branch milestone', run: openAddReference },
    { key: 'refresh', title: 'Refresh the results', icon: 'refresh', keywords: 'reload update', run: refreshAll },
  ]);

  // r / shift r: the next / previous reference
  useEffect(() => {
    if (!show_refs || !several) return;
    const onKeyDown = event => {
      // without a key: Chrome, when people pick a suggestion of an <input list>
      if (event.key?.toLowerCase() !== 'r' || event.ctrlKey || event.metaKey || event.altKey || event.defaultPrevented || event.repeat) return;
      if (is_typing(event.target) || event.target.closest?.(`.${Classes.OVERLAY}`)) return;
      event.preventDefault();
      step(event.shiftKey ? -1 : 1);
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
        if (drop.kind === 'swap') swap(drop.key === 'new' ? dragging : drop.key);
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

  const add_button = <AddReferencePick row={adding_row}/>;

  const swap_button = <Tooltip content={`Swap ${compared[0].label} and ${compared[1].label}`} hoverOpenDelay={300}>
    <Button className="qa-swap" size="small" variant="outlined" icon="swap-vertical" aria-label={`Swap ${compared[0].label} and ${compared[1].label}`} onClick={() => swap(selected.ref_index ?? 0)}/>
  </Tooltip>;
  // the page's link and refresh: once, at the end of the new results' row
  const page_actions = <span className="qa-row-end has-actions">
    <CopyLinkButton size="small" {...link} url={() => link_with_layers(project)}/>
    <Tooltip content={several ? 'Reload the results compared: new and the references' : 'Reload the results compared: new and the reference'} hoverOpenDelay={300}>
      <Button size="small" variant="minimal" icon="refresh" className={Classes.TEXT_MUTED} aria-label="Reload the results compared" disabled={!new_commit?.is_loaded} onClick={refreshAll}/>
    </Tooltip>
  </span>;
  const scrolling = scrolls(references);
  const new_label = new_side.label;
  const names_pending = new_side.name_pending || references.some((r, i) => r.name_pending && (r.is_shown || !!side_of(i)));
  const reference_rows = references.map((reference, index) => {
    // "+ Reference" is at the end of the last row, or in the footer
    const add_here = !scrolling && index === references.length - 1 ? add_button : null;
    const actions = {
      remove: several ? () => remove(index) : undefined,
      move: by => move(index, by),
    };
    if (!reference.is_shown) return <PickerRow key={index} value={picker_row(index)}><OtherReference
      reference={reference}
      page_project={project}
      new_label={new_label}
      fields={fields}
      together_mode={together_mode}
      shown={!!side_of(index)}
      baseline_button={baseline_button(index, reference.display_label)}
      row={row(index, actions)}
      handle={handle(index)}
      add_button={add_here}

      match={<MatchTag counts={counts.get(index)} name={reference.display_label} new_label={new_label} onClick={() => select(index)}/>}
      actions={{
        ...actions,
        select: baseline === 'new' || baseline === null ? () => select(index) : undefined,
        setBase: () => setBaseline(index),
        setBatch: event => changeAt(index, (latest, at) => update_reference(latest, at, { batch: event?.target?.value ?? event })),
        setFilter: filter => changeAt(index, (latest, at) => update_reference(latest, at, { filter }), { replace: true }),
        canMove: by => can_move(index, by),
        rename: label => changeAt(index, (latest, at) => rename_reference(latest, at, label)),
        toggle: () => toggleShown(index),
        toggleMode: () => setTogetherMode(together_mode === 'all' ? 'one' : 'all'),
        duplicate: () => duplicate(index),
        swap: can_swap(index) ? () => swap(index) : undefined,
      }}
    /></PickerRow>;
    const { className, props } = row(index, actions);
    // one row is tinted: the baseline. With new as the baseline, the row new is compared with says so
    const versus = baseline === 'new';
    const row_kind = baseline === index ? 'is-base' : versus ? 'is-versus' : several ? 'is-selected' : '';
    return <div key={index} className={`qa-row is-compared ${row_kind} ${className}`} style={{ '--side-color': ref_side.color.css }} data-index={index} tabIndex={-1} role="group" aria-label={`Reference ${ref_side.label}${baseline === index ? ', the baseline' : versus ? `, compared with ${new_label}` : ''}`} {...props}>
      <PickerRow value={picker_row(index)}><CommitNavbar
        update={update}
        commit={ref_commit}
        batch={ref_batch}
        filter={selected.filter_batch_ref}
        project={project}
        selected={selected}
        type="ref"
        same_as_new={same_as_new && reference.origin?.kind !== 'same-runs'}
        references={references}
        side={ref_side}
        handle={handle(index)}
        slot={several
          // locked while it's the baseline; with new as the baseline, unchecking it hands its place to another shown
          ? <><ShownCheckbox name={ref_side.label} checked locked={together_mode !== 'all' || handover_of(resolved) === null} onChange={() => toggleShown(index)}/>{baseline_button(index, ref_side.label)}</>
          : <span aria-hidden>vs</span>}
        badge={baseline === index ? <BaselineBadge/> : versus && <ComparedBadge name={ref_side.label} new_label={new_label}/>}
        // none has one: the page says it (matching/UnrelatedReference.jsx)
        match={!comparison.unrelated_reference && <MatchTag counts={counts.get(index)} name={ref_side.label} new_label={new_label}/>}
        onCopy={() => duplicate(index)}
        onMove={several ? by => move(index, by) : undefined}
        canMove={by => can_move(index, by)}
        // people removed it: '', not undefined, that waits for the default one
        context={selected.ref_commit_id === '' ? <span className="qa-text">No reference: pick one</span> : reference.origin?.kind === 'error' ? undefined : why_text(reference, ref_commit, new_label, fields, picked)}
        who={who_of(reference, ref_commit, fields)}
        shows_id={!is_new_commit(reference)}
        extra={<span className="qa-row-end">{add_here}</span>}
        reference_label={ref_side.label}
        new_label={new_label}
      /></PickerRow>
    </div>;
  });

  return <Ledger ref={header} className="qa-comparison-header" role="region" aria-label="What we compare">
    <div className={`qa-row ${baseline === 'new' ? 'is-base' : ''} ${row_class('new')}`} style={{ '--side-color': new_side.color.css }} data-index="new" role="group" aria-label={`New results${baseline === 'new' ? ', the baseline' : ''}`} {...row_props('new')}>
      <PickerRow value={picker_row('new')}><CommitNavbar
        update={update}
        commit={new_commit}
        batch={new_batch}
        filter={selected.filter_batch_new}
        project={project}
        selected={selected}
        type="new"
        new_label={new_label}
        side={new_side}
        handle={handle('new')}
        // the new results are always shown: no checkbox, the swap button is always there instead
        slot={show_refs && <>{swap_button}{several && baseline_button('new', new_label)}</>}
        badge={baseline === 'new' && <BaselineBadge/>}
        // the same results, as one more reference: to compare them with another of their batches, or another filter
        onCopy={show_refs && resolved.new_commit_id ? () => add({ project: selected.new_project ?? project, commit_id: resolved.new_commit_id, batch: selected.selected_batch_new || 'default', filter: selected.filter_batch_new ?? '', copy: true }) : undefined}
        context={new_text(new_commit)}
        who={!is_placeholder_commit(new_commit?.id) && <WhoWhen commit={new_commit}/>}
        extra={page_actions}
        reference_label={ref_side.label}
      /></PickerRow>
    </div>
    {/* what's compared, said when it changes. Once, with names: nothing while we don't know them */}
    {show_refs && <span className="qa-visually-hidden" role="status">
      {!names_pending && <>Comparing {new_label}{baseline === 'new' ? ', the baseline,' : ''} with {references.filter((r, i) => r.is_shown || together_mode !== 'all' || !!side_of(i)).map(r => `${r.is_shown ? ref_side.label : r.display_label}${baseline === r.index ? ' (the baseline)' : r.is_shown && baseline === 'new' ? ' (what improved or got worse is vs this one)' : ''}`).join(', ')}</>}
    </span>}
    {show_refs && (scrolling
      ? <ScrollingReferences references={references} ref_index={selected.ref_index} add_button={add_button}>{reference_rows}</ScrollingReferences>
      : reference_rows)}
  </Ledger>;
};

// For the tests: what the header says about a reference
export { why_text };
