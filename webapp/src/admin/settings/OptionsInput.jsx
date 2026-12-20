// A list field of a record that offers values to pick (`field.options`: [{value, label, group}], e.g. the events of
// notifications), grouped, searched by label, value or group.
// - `field.typed`: a regular expression of the other values that can be typed, e.g. patterns like auth.*, or emails
// - `field.search === 'users'`: users are searched as people type (Admin → Users' search), picked by user name
import { useEffect, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Button, Menu, MenuDivider, MenuItem } from "@blueprintjs/core";
import { MultiSelect } from "@blueprintjs/select";

import { usersQuery } from "../api";


export const optionLabel = (field, value) => field.options?.find(option => option.value === value)?.label ?? value;

const normalize = text => String(text ?? '').toLowerCase();

export const matchesOption = (query, option) => {
  const text = normalize(`${option.label} ${option.value} ${option.group ?? ''}`);
  return normalize(query).split(/\s+/).filter(Boolean).every(word => text.includes(word));
};

// What can be typed besides the options
export const canType = (field, query) => !!field.typed && !!query.trim() && new RegExp(field.typed).test(query.trim());

const userOption = user => ({ value: user.user_name, label: user.full_name ? `${user.full_name} (${user.user_name})` : user.user_name, group: 'Users' });

// What people type, once they pause
const useDebounced = (value, delay = 250) => {
  const [debounced, setDebounced] = useState(value);
  useEffect(() => {
    const timer = setTimeout(() => setDebounced(value), delay);
    return () => clearTimeout(timer);
  }, [value, delay]);
  return debounced;
};

// Users found by name as people type
const useUserOptions = (enabled, query) => {
  const search = useDebounced(query.trim());
  const { data } = useQuery({ ...usersQuery({ search, status: 'active' }), enabled: enabled && search.length > 0 });
  return enabled && search ? (data?.users ?? []).map(userOption) : [];
};


export const OptionsInput = ({ id, field, value, onChange, intent }) => {
  const [query, setQuery] = useState('');
  const users = useUserOptions(field.search === 'users', query);
  // labels of the users picked here: the others show their user name
  const [known, setKnown] = useState({});
  const items = [...field.options, ...users.filter(user => !field.options.some(option => option.value === user.value))];
  const labelled = v => field.options.find(option => option.value === v) ?? known[v] ?? { value: v, label: v };
  const selected = value.map(labelled);
  const is_selected = option => value.includes(option.value);
  const toggle = option => {
    if (option.group === 'Users') setKnown(current => ({ ...current, [option.value]: option }));
    onChange(is_selected(option) ? value.filter(v => v !== option.value) : [...value, option.value]);
  };

  const renderItem = (option, { handleClick, handleFocus, modifiers }) => modifiers.matchesPredicate ? <MenuItem
    key={option.value}
    active={modifiers.active}
    icon={is_selected(option) ? 'tick' : 'blank'}
    text={option.label}
    label={option.label === option.value ? undefined : option.value}
    onClick={handleClick}
    onFocus={handleFocus}
    shouldDismissPopover={false}
    roleStructure="listoption"
  /> : null;

  // the options under their group's title
  const renderList = ({ filteredItems, renderItem, itemsParentRef, renderCreateItem, query }) => {
    const rendered = [];
    let group = null;
    filteredItems.forEach((option, index) => {
      if (option.group && option.group !== group) {
        group = option.group;
        rendered.push(<MenuDivider key={`group-${group}`} title={group}/>);
      }
      rendered.push(renderItem(option, index));
    });
    const create = canType(field, query) && !items.some(option => option.value === query.trim()) ? renderCreateItem() : null;
    return <Menu ulRef={itemsParentRef} role="listbox" style={{ maxHeight: 320, overflow: 'auto' }}>
      {create}
      {rendered.length ? rendered : !create && <MenuItem disabled text={field.search === 'users' && query.trim() ? "No user matches" : "Nothing matches"}/>}
    </Menu>;
  };

  return <MultiSelect
    items={items}
    selectedItems={selected}
    query={query}
    onQueryChange={setQuery}
    itemPredicate={(q, option) => option.group === 'Users' || matchesOption(q, option)}
    itemRenderer={renderItem}
    itemListRenderer={renderList}
    itemsEqual="value"
    onItemSelect={toggle}
    tagRenderer={option => option.label}
    createNewItemFromQuery={q => ({ value: q.trim(), label: q.trim() })}
    createNewItemRenderer={(q, active, handleClick) => <MenuItem
      key="create"
      icon="add"
      text={<>Use <code>{q.trim()}</code></>}
      active={active}
      onClick={handleClick}
      shouldDismissPopover={false}
    />}
    resetOnSelect
    placeholder={field.placeholder ?? 'Choose…'}
    popoverProps={{ minimal: true, matchTargetWidth: true }}
    tagInputProps={{
      intent,
      // Enter picks the highlighted option: it must not also submit the form around
      inputProps: { id, 'aria-label': field.label, onKeyDown: event => { if (event.key === 'Enter') event.preventDefault(); } },
      onRemove: (_tag, index) => onChange(value.filter((_, i) => i !== index)),
      rightElement: value.length > 0 ? <Button icon="cross" aria-label={`Clear ${field.label}`} variant="minimal" onClick={() => onChange([])}/> : undefined,
    }}
    fill
  />;
};
