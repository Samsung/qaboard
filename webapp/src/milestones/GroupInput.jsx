// The group of a milestone: any text, or one of the groups the project's milestones use already, listed under the box.
//   <GroupInput id="group" groups={groups_of(list)} value={group} onChange={setGroup}/>
// What people type is the value at once: they don't have to pick it in the list.
import { useState } from "react";
import { MenuItem } from "@blueprintjs/core";
import { Suggest } from "@blueprintjs/select";

import { normalize_group } from "./api";


const is_open = input => input.getAttribute('aria-expanded') === 'true';

export const GroupInput = ({ groups, value, onChange, inputProps, fill = true }) => {
  // all the groups show until people type: with a group already, they may want another
  const [typed, setTyped] = useState(false);

  const renderGroup = (group, { handleClick, handleFocus, modifiers }) => modifiers.matchesPredicate ? <MenuItem
    key={group.name}
    icon="folder-close"
    text={group.name}
    label={String(group.count)}
    active={modifiers.active}
    onClick={handleClick}
    onFocus={handleFocus}
    roleStructure="listoption"
  /> : null;

  return <Suggest
    items={groups}
    itemsEqual="name"
    selectedItem={null}
    inputValueRenderer={group => group.name}
    query={value}
    onQueryChange={(query, event) => {
      // without an event, the list only gives back the value it has
      if (event) setTyped(true);
      if (query !== value) onChange(query);
    }}
    itemPredicate={(query, group) => !typed || group.name.toLowerCase().includes(query.toLowerCase())}
    itemRenderer={renderGroup}
    onItemSelect={group => onChange(group.name)}
    // first, so that Enter keeps what was typed rather than pick the first group that looks like it
    createNewItemPosition="first"
    createNewItemFromQuery={query => ({ name: normalize_group(query) })}
    createNewItemRenderer={(query, active, handleClick) => normalize_group(query) ? <MenuItem
      key="new-group"
      icon="add"
      text={<>New group <strong>{normalize_group(query)}</strong></>}
      active={active}
      onClick={handleClick}
      roleStructure="listoption"
    /> : undefined}
    noResults={<MenuItem disabled text="No groups yet: type a name to make one" roleStructure="listoption"/>}
    popoverProps={{ minimal: true, matchTargetWidth: fill }}
    inputProps={{
      leftIcon: 'folder-close',
      maxLength: 200,
      ...inputProps,
      onFocus: () => setTyped(false),
      onKeyDown: event => {
        if (!is_open(event.currentTarget)) return;
        // they are for the list: they must not also submit the form, or close the dialog, around
        if (event.key === 'Enter') event.preventDefault();
        if (event.key === 'Escape') event.stopPropagation();
      },
    }}
    fill={fill}
  />;
};
