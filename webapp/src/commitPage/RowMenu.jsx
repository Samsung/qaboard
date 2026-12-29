// The start of each row's ⋯ menu in the commit page's header: what's done to the row. The same for all rows, in the same
// order, whichever component shows them (CommitNavbar.jsx, OtherReference in ComparisonHeader.jsx).
// - It says what the pickers say (HeaderPickers.jsx): results are *added* as a reference, or *swapped*, and rows have their name
//   and their color. Replacing a row's results is what pickers do ("as ref", "as new"), not this menu.
// - It only changes what people see, and says so: what changes things for everyone, like renaming a batch, is further down.
import { MenuDivider, MenuItem } from "@blueprintjs/core";

import { usePickerRow } from "./HeaderPickers";


// "● main": a row's name, as in its picker
const RowName = ({ side }) => <span style={{ display: 'inline-flex', alignItems: 'baseline', maxWidth: 160, verticalAlign: 'bottom' }}>
  {!!side.color && <span aria-hidden style={{ flex: 'none', width: 8, height: 8, marginRight: 4, borderRadius: '50%', background: side.color.css }}/>}
  <span title={side.label} style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{side.label}</span>
</span>;

// new_side, ref_side: {label, color}, the results that swap. is_new: it's new's row
// menu_picker: usePickerFromMenu(), the menu closes before what it opens
// Without its function, an item isn't there (onSwap: null when it can't yet)
export const RowMenuItems = ({ is_new, new_side, ref_side, menu_picker, onBaseline, onSelect, onSwap, onAdd, onRename, onMove, canMove, onRemove, several = false }) => {
  const row = usePickerRow();
  // not runs outside git, nor a branch's name while its commit loads
  const has_id = /^[0-9a-f]{7,64}$/i.test(row?.commit_id ?? '');
  return <>
    <MenuDivider title="Only changes what you see"/>
    {!!onBaseline && <MenuItem icon="alignment-bottom" text="Make it the baseline" onClick={onBaseline}/>}
    {/* when a reference is the baseline, it's the one compared: the same as above */}
    {!!onSelect && <MenuItem icon="comparison" text={<>Compare <RowName side={new_side}/> with it</>} label="r" onClick={onSelect}/>}
    {onSwap !== undefined && <MenuItem icon="swap-vertical" text={<>Swap <RowName side={new_side}/> and <RowName side={ref_side}/></>} disabled={!onSwap} onClick={onSwap ?? undefined}/>}
    {!!onAdd && <MenuItem icon="plus" text={is_new ? 'Add as a reference' : 'Add as another reference'} label="to change its batch or filter" onClick={onAdd}/>}
    {!!row && <MenuItem className="qa-phones-only" icon="search" text="Add other results as a reference…" onClick={() => menu_picker.open('add')}/>}
    {has_id && <MenuItem icon="git-repo" text="Show runs of this commit from another project…" onClick={() => menu_picker.open(row.key, { projects_of: row.commit_id })}/>}
    <MenuItem icon="edit" text="Name these results…" label="F2" htmlTitle="What this page and its link call them, e.g. “ISP v2”. The branch and the batch keep their names." onClick={onRename}/>
    {!!onMove && <>
      <MenuItem icon="arrow-up" text="Move up" label="Alt ↑" disabled={!canMove(-1)} onClick={() => onMove(-1)} shouldDismissPopover={false}/>
      <MenuItem icon="arrow-down" text="Move down" label="Alt ↓" disabled={!canMove(1)} onClick={() => onMove(1)} shouldDismissPopover={false}/>
    </>}
    {!!onRemove && <MenuItem icon="cross" text="Remove from comparison" label={several ? 'Del' : undefined} onClick={onRemove}/>}
    <MenuDivider/>
  </>;
};
