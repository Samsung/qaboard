import { useIsPhone } from "./sider/siderState";
import styled from "styled-components";

import { Suggest } from "@blueprintjs/select";
import {
  Classes,
  Intent,
  ControlGroup,
  Navbar,
  NavbarGroup,
  InputGroup,
  MenuItem,
  Button,
  Spinner,
  Tooltip,
} from "@blueprintjs/core";

import { Suspense, lazy, useRef, useState } from "react";
import { useRouter } from "./routing/router";
import { format_local_date, parse_local_date } from "./utils/dateRange";
import { path_segment, updateSelected } from "./routing/selection";
import { ComparisonHeader } from "./commitPage/ComparisonHeader";
import { RunHeader } from "./simulation/RunHeader";
import { SelectBatchesNav } from "./components/tuning/SelectBatches";
import { useBranches } from "./hooks/projects";
import { useCommitsList, useComparison } from "./comparison/useComparison";
import { useListView } from "./commitLists/commitsList";
import { useUrlText } from "./hooks/useUrlText";

import { sider_width } from "./sider/parts";
import { CopyLinkButton } from "./components/CopyLinkButton";
import { list_title, history_title } from "./routing/pageTitle";

const DateRangeInput = lazy(() => import("./components/DateRangeInput"));




const renderBranch = (item, { handleClick, modifiers }) => {
  if (typeof item === 'object' && item.committer)
    return <MenuItem
      active={modifiers.active}
      icon="person"
      key={`committer:${item.committer}`}
      onClick={handleClick}
      text={<span>Commits by <strong>{item.committer}</strong></span>}
    />;
  return (
    <MenuItem
      active={modifiers.active}
      icon="git-branch"
      key={item}
      onClick={handleClick}
      text={item}
    />
  );
};
const renderNewItem = (query, active, handleClick)  => {
  return <MenuItem
      icon="git-commit"
      text={<span><strong>Go to commit:</strong> {query}</span>}
      label="↓ then Enter"
      active={active}
      onClick={handleClick}
      shouldDismissPopover={false}
  />

}
                


// What we look for in branch names, in searches like "fix" or "speed branch:feature -wip"
export const branch_query = search => {
  const qualified = search.match(/(?:^|\s)branch:(?:"([^"]*)"?|(\S+))/i);
  if (qualified) return (qualified[1] ?? qualified[2]).trim();
  const words = search.trim().split(/\s+/).filter(word => !word.startsWith('-') && !word.includes(':'));
  return words.length === 1 ? words[0].replace(/"/g, '') : '';
}

// Who the search is about: "committer:alice", or a word that starts the name of someone who committed in the list
export const committer_query = search => {
  const qualified = search.match(/(?:^|\s)(?:committer|author):(?:"([^"]*)"?|(\S+))/i);
  if (qualified) return { text: (qualified[1] ?? qualified[2]).trim(), qualified: true };
  const words = search.trim().split(/\s+/).filter(word => word && !word.startsWith('-') && !word.includes(':'));
  return { text: words.length === 1 ? words[0].replace(/"/g, '') : '', qualified: false };
};

// The committers of the commits listed whose name matches the search, those whose name it is first
export const matching_committers = (search, commits, limit = 5) => {
  const { text, qualified } = committer_query(search ?? '');
  if (!text) return [];
  const lower = text.toLowerCase();
  const names = [...new Set((commits ?? []).map(commit => commit.committer_name).filter(Boolean))];
  // "committer:alice" says who: offered even when none of their commits is listed
  if (qualified && !names.some(name => name.toLowerCase() === lower)) names.push(text);
  const starts = name => name.toLowerCase().split(/[\s._-]+/).some(part => part.startsWith(lower));
  return names
    .filter(name => name.toLowerCase().includes(lower) && (starts(name) || lower.length >= 3))
    .sort((a, b) => (b.toLowerCase() === lower) - (a.toLowerCase() === lower) || a.localeCompare(b))
    .slice(0, limit);
};

// What Enter goes to without arrow keys: the committer the search names ("committer:alice", or a committer's full
// name). Not branches: "master" filters the commits for that word, their arrow keys go to the branch.
export const exact_pick = (search, items) => {
  const { text: who, qualified } = committer_query(search ?? '');
  if (!who) return null;
  return items.find(item => typeof item === 'object' && item.committer
    && (item.committer.toLowerCase() === who.toLowerCase() || qualified)) ?? null;
};

export function filterBranch(query, branch) {
  // committers are matched already
  if (typeof branch === 'object') return true;
  const text = branch_query(query ?? '');
  // e.g. "fix crash" or "committer:alice" are not about branches
  if (!text) return !(query ?? '').trim();
  return branch.toLowerCase().indexOf(text.toLowerCase()) >= 0;
}


// "From" and "to" in the date inputs, before the dates
const DateLabel = styled.span.attrs({ className: `${Classes.TEXT_MUTED} qa-date-label`, 'aria-hidden': true })`
  display: inline-block;
  padding: 0 4px 0 8px;
  line-height: 30px;
  font-size: 13px;
`;

// One row that never wraps: the search boxes get narrower with the content area (cqi: % of the navbar's width)
const StyledNavbar = styled(Navbar)`
   position: fixed !important;
   top: 0;
   padding-left: calc(${sider_width} + var(--qa-menu-room)) !important;
   display: flex;
   align-items: center;
   gap: 12px;
   container-type: inline-size;
   > .${Classes.NAVBAR_GROUP} {
     float: none;
   }
   > .${Classes.NAVBAR_GROUP}:last-child {
     margin-left: auto;
     min-width: 0;
     gap: 8px;
     --batch-select-max-width: clamp(150px, 26cqi, 360px);
   }
   /* a long batch's name is cut, instead of going over what's around the button */
   > .${Classes.NAVBAR_GROUP}:last-child .${Classes.BUTTON}-text {
     min-width: 0;
   }
   /* phones: one row that fits. The dates are shorter, without "From" and "to" (still their names); the link button
      goes (the browser shares pages), on Trends the refresh button too; the batch is cut; the search and the filter
      are an icon, over the whole bar once focused. On the narrowest screens, what's left scrolls in the bar, never
      the page */
   @media (max-width: 640px) {
     gap: 4px;
     padding-right: 0 !important;
     overflow-x: auto;
     overflow-y: hidden;
     scrollbar-width: none;
     > .${Classes.NAVBAR_GROUP} { flex: 0 0 auto; }
     > .${Classes.NAVBAR_GROUP}:first-child { margin-left: 4px !important; }
     > .${Classes.NAVBAR_GROUP}:last-child { padding-right: 8px; gap: 4px; --batch-select-max-width: 80px; }
     > .${Classes.NAVBAR_GROUP}:last-child .${Classes.BUTTON} { position: relative; overflow: hidden; justify-content: flex-start; }
     .${Classes.CONTROL_GROUP} .${Classes.INPUT_GROUP} { width: 92px !important; }
     .${Classes.CONTROL_GROUP} .${Classes.INPUT} { width: 100% !important; padding: 0 6px !important; font-size: 13px; }
     .qa-date-label, .qa-hide-phone { display: none; }
     .qa-nav-search .${Classes.INPUT_GROUP} { width: 32px !important; }
     .qa-nav-search .${Classes.INPUT} { width: 100% !important; }
     /* a tap on the icon focuses the field */
     .qa-nav-search .${Classes.INPUT_GROUP} > .${Classes.ICON} { pointer-events: none; }
     .qa-nav-search .${Classes.INPUT_GROUP}:not(:focus-within) {
       input { cursor: pointer; padding-right: 0 !important; }
       input::placeholder { color: transparent; }
       .${Classes.INPUT_ACTION} { display: none; }
     }
     /* focused: the field takes the whole bar. What is behind goes (the dates' edge used to peek out), and the
        suggestions' popover, anchored to the field's wrapper, opens under the whole field */
     /* (on the commits list the input group is the popover's target itself; on Trends it's in a span) */
     .qa-nav-search .${Classes.POPOVER_TARGET}:focus-within, span.qa-nav-search:focus-within {
       position: absolute;
       z-index: 1;
       top: 10px;
       left: calc(var(--qa-menu-room) + 8px);
       right: 8px;
       width: auto !important;
       box-sizing: border-box;
     }
     span.qa-nav-search:focus-within .${Classes.INPUT_GROUP} { width: 100% !important; }
     &:has(.qa-nav-search :focus-within) > .${Classes.NAVBAR_GROUP}:first-child,
     &:has(.qa-nav-search :focus-within) > .${Classes.NAVBAR_GROUP}:last-child > :not(.qa-nav-search) { visibility: hidden; }
   }
   /* the narrowest phones (360 px): smaller dates, so that Trends' bar fits too, its batch and filter in view */
   @media (max-width: 380px) {
     .${Classes.CONTROL_GROUP} .${Classes.INPUT_GROUP} { width: 84px !important; }
     .${Classes.CONTROL_GROUP} .${Classes.INPUT} { font-size: 12px; padding: 0 4px !important; }
   }
`

// When comparing commits: a row for each side (commitPage/ComparisonHeader.jsx). The simulation is about one run.
const CommitsNavbars = () => {
  const { selected_views } = useComparison();
  return selected_views.includes('simulation') ? <RunHeader/> : <ComparisonHeader/>;
};


const NO_DATES = [null, null];

// Lists of commits: pick the dates, filter, go to a branch or a commit
const CommitsListNavbar = () => {
  const { history } = useRouter();
  const phone = useIsPhone();
  const list = useCommitsList();
  const { project } = list;
  const { selected, new_commit, new_batch } = useComparison();
  // We only fetch branches once users start searching
  const [wants_branches, setWantsBranches] = useState(false);
  const [today] = useState(() => new Date());
  // The search goes in the URL when users pause typing: it searches commits (CiCommitList) and branches
  const [search, onSearchChange] = useUrlText(selected.search, query => updateSelected({ search: query || undefined }, { replace: true }), 300);
  const [filter, onFilterChange] = useUrlText(selected.filter_batch_new, value => updateSelected({ filter_batch_new: value }, { replace: true }));
  const branch_search = branch_query(selected.search);
  const { data: branches = [] } = useBranches(project, branch_search, { enabled: wants_branches && (!!branch_search || !selected.search.trim()) });
  // Searches like "alice" also offer the commits of the people who committed in the list
  const committers = matching_committers(search, list.commits).map(committer => ({ committer }));
  // the exact match first: it's the item Enter picks
  const pick = exact_pick(search, [...committers, ...branches]);
  const items = pick ? [pick, ...[...committers, ...branches].filter(item => item !== pick)] : [...committers, ...branches];
  // Enter keeps filtering: it only goes to a branch, a committer or a commit after users picked one with the arrow
  // keys, or when a committer is named (e.g. "committer:alice")
  const picked = useRef(false);
  const onSearchKeyDownCapture = event => {
    if (event.key === 'ArrowDown' || event.key === 'ArrowUp')
      picked.current = true;
    else if (event.key === 'Enter' && !picked.current && !pick)
      event.stopPropagation();
  };

  const handleBranchChange = branch => {
    if (typeof branch === 'object' && branch.committer)
      updateSelected({ committer: branch.committer, search: undefined });
    else if (branch.commit !== undefined && branch.commit !== null)
      history.push(`/${path_segment(project)}/commit/${path_segment(branch.commit)}`);
    else
      updateSelected({ branch });
  };
  const { view } = useListView({ selected, has_scope: list.has_scope });
  // batches are listed whatever their dates, until people pick some
  const no_dates = view === 'batches' && !selected.has_dates && !selected.search?.trim();
  const date_range = no_dates ? NO_DATES : list.date_range;
  const changeDates = new_date_range => {
    if (new_date_range[0] === null && new_date_range[1] === null)
      return
    // a day picked alone: until today, or only it
    const [from, to] = no_dates ? [new_date_range[0] ?? new_date_range[1], new_date_range[1] ?? today] : [new_date_range[0] ?? date_range[0], new_date_range[1] ?? date_range[1]];
    updateSelected({ from, to }, { replace: true })
  }

  const { route } = selected;
  // the range's ends say what they are: "From Dec 5, 2026" "to Dec 8, 2026"
  const date_inputs_props = [
    { style: { width: '150px' }, placeholder: 'the first', 'aria-label': 'From (the first day)', leftElement: <DateLabel>From</DateLabel> },
    { style: { width: '130px' }, placeholder: 'today', 'aria-label': 'To (the last day)', leftElement: <DateLabel>to</DateLabel> },
  ]
  // searches look at all the commits (see useCommitsList)
  const is_searching = route.is_commits && !!selected.search?.trim()
  return (
    <StyledNavbar>
      <NavbarGroup style={{marginLeft: '20px'}}>
        {/* Until the picker loads, the same inputs, so that the navbar doesn't move */}
        <Suspense fallback={<ControlGroup>
          {date_range.map((date, index) => <InputGroup key={index} {...date_inputs_props[index]} value={format_local_date(date)} disabled readOnly/>)}
        </ControlGroup>}>
        <Tooltip content="Searches look at all the commits, whatever the dates." disabled={!is_searching}>
        <DateRangeInput
          startInputProps={date_inputs_props[0]}
          endInputProps={date_inputs_props[1]}
          disabled={is_searching}
          value={date_range}
          maxDate={today}
          allowSingleDayRange
          formatDate={date => format_local_date(date)}
          parseDate={str => parse_local_date(str)}
          onChange={changeDates}
          shortcuts
        />
        </Tooltip>
        </Suspense>
        {/* on Trends, phones give its room to the batch */}
        <div style={{marginLeft: '5px'}} className={route.is_history ? 'qa-hide-phone' : undefined}>
          <Tooltip content="Check for new commits">
            <Button icon="refresh" aria-label="Check for new commits" disabled={list.isFetching} minimal onClick={() => list.refetch()}/>
          </Tooltip>
        </div>
        <CopyLinkButton className={`${Classes.TEXT_MUTED} qa-hide-phone`} text={route.is_history ? history_title({ project, branch: selected.branch }) : list_title({ project, branch: selected.branch, committer: selected.committer })}/>
        {list.isFetching && <div style={{marginLeft: '15px'}}><Spinner size={16} /></div>}
      </NavbarGroup>
      <NavbarGroup align="right">
        {route.is_history && <SelectBatchesNav
          commit={new_commit}
          batch={new_batch}
          onChange={event => updateSelected({ selected_batch_new: event.target.value, selected_batch_ref: event.target.value })}
          hide_counts
        />}
        {route.is_commits && <div className="qa-nav-search" style={{display: 'contents'}} onKeyDownCapture={onSearchKeyDownCapture}>
            <Suggest
              query={search}
              itemPredicate={filterBranch}
              createNewItemFromQuery={query => ({commit: query.trim()})}
              createNewItemRenderer={renderNewItem}
              items={items}
              itemsEqual={(a, b) => (typeof a === 'object' ? (a.committer ? `committer:${a.committer}` : `commit:${a.commit}`) : a) === (typeof b === 'object' ? (b.committer ? `committer:${b.committer}` : `commit:${b.commit}`) : b)}
              itemRenderer={renderBranch}
              inputValueRenderer={item => typeof item === 'string' ? item : item.committer ?? item.commit}
              noResults={<MenuItem disabled={true} text="No results." />}
              onItemSelect={handleBranchChange}
              inputProps={{
                leftIcon: 'filter',
                intent: !!search ? Intent.PRIMARY : null,
                // Suggest only reads the placeholder from inputProps
                placeholder: phone ? "Search, or go to a branch or commit…" : "Search commits, or go to a branch, committer or commit…",
                style: {width: 'clamp(180px, 40cqi, 350px)'},
              }}
              onQueryChange={query => {
                picked.current = false;
                setWantsBranches(true);
                onSearchChange(query);
              }}
            />
        </div>}
        {route.is_history && <span className="qa-nav-search">
          <InputGroup
            value={filter}
            placeholder="Filter runs: path, tag, key:value…"
            title="Filter runs by path, configuration, platform, tag or tuning parameters (key:value)"
            aria-label="Filter runs"
            intent={filter ? Intent.PRIMARY : undefined}
            onChange={onFilterChange}
            type="text"
            leftIcon="filter"
            rightElement={filter ? <Button size="small" variant="minimal" icon="cross" aria-label="Clear the filter" onClick={() => onFilterChange('')}/> : undefined}
            style={{width: 'clamp(150px, 30cqi, 320px)'}}
          /></span>}
      </NavbarGroup>
    </StyledNavbar>
  );
}


const AppNavbar = () => {
  const { selected } = useComparison();
  // the Access page, the project's other Admin pages and the Inputs pages have nothing to search or filter here. The
  // Runs page has its own filters.
  if (selected.route.is_access || selected.route.is_project_admin || selected.route.is_inputs || selected.route.is_runs) return <StyledNavbar aria-hidden="true"/>;
  return selected.route.is_commit ? <CommitsNavbars/> : <CommitsListNavbar/>;
}

export default AppNavbar;
