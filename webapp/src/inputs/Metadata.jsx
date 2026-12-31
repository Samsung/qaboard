// The Inputs page's metadata sidebar, like a dataset browser's (FiftyOne's): each key of the inputs' data.metadata,
// by name, with a hint of its type, and
// - numbers: a histogram above a range slider, and min/max inputs ({key: {min, max}} in the URL's `meta`). Numbers
//   written as text ("800") count as numbers (the server reads them so, without changing them). Positive numbers
//   spanning decades can be on a log scale, guessed from their name and values, that users can change (scale.js);
// - text, true/false, and numbers with few values: their most common values to tick, with how many inputs have each,
//   and, with more than a few, a text box: typing keeps the inputs whose value has the words ({key: {text: words}}),
//   and lists these values. Once values are ticked or left out they are the filter, and the box only finds others.
//   A value is ticked to keep the inputs that have it, or left out with the button next to it ({key: {not: [values]}}); "Invert" turns one into the other.
//   Keys whose values are all different (capture ids) only have the search: any 20 of them would say nothing.
// Keys with one value (every input has it, or none) say so on one line.
// The server's facets: backend/backend/inputs/catalog.py (metadata_facets, metadata_values).
import { useEffect, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import styled from "styled-components";
import { Button, Checkbox, Classes, Colors, Icon, InputGroup, Intent, RangeSlider, SegmentedControl, Spinner, Tag } from "@blueprintjs/core";

import {
  stringify_meta, toggle_meta, exclude_meta, invert_meta, set_meta_range, set_meta_text, max_meta_text, is_range, is_text, is_excluded, format_number, describe_meta, metadataValuesQuery,
} from "./api";
import { can_log, guess_scale, scale_of, bin_range } from "./scale";
import { usePrefsStore } from "../stores/prefs";
import { useDebounced } from "../utils/useDebounced";


// Numbers with this many values or fewer are ticked like text (0/1 flags, two exposures): a range would be slower
export const few_numbers = 3;
// How a key is filtered: 'range' or 'values'. Its filter in the URL wins (a link may tick numbers).
export const facet_kind = (facet, filter) => {
  if (is_range(filter)) return 'range';  // without a histogram (no numbers here): says so
  if (is_excluded(filter) || is_text(filter) || filter?.length) return 'values';
  return facet.type === 'number' && facet.distinct > few_numbers && facet.histogram?.length > 0 ? 'range' : 'values';
};

const types = {
  number: { icon: 'numerical', title: 'Numbers' },
  string: { icon: 'font', title: 'Text' },
  boolean: { icon: 'switch', title: 'True or false' },
  mixed: { icon: 'asterisk', title: 'Values of several types' },
};
const type_of = facet => facet.type === 'number' && facet.numbers_as_text
  ? { icon: 'numerical', title: 'Numbers (some written as text, e.g. "800": filtered as numbers)' }
  : types[facet.type] ?? types.mixed;
const value_label = (facet, value) => {
  if (value === '') return <em>empty</em>;
  if (facet.type === 'boolean') return value === 'true' ? 'True' : value === 'false' ? 'False' : value;
  // 0.06666666666666667 => 0.0667 (the full value in the tooltip)
  if (facet.type === 'number' && value.length > 8 && Number.isFinite(Number(value))) return format_number(Number(value));
  return value;
};

const Section = styled.section`
  .qa-meta-type {
    flex: none;
    display: inline-flex;
    color: ${Colors.GRAY3};
  }
  .qa-meta-search {
    margin: 2px 0 4px 22px;
  }
  .qa-meta-range {
    padding: 2px 8px 6px 22px;
  }
  .qa-meta-values li {
    display: flex;
    align-items: center;
  }
  .qa-meta-values li > .${Classes.CHECKBOX} {
    flex: 1;
    min-width: 0;
  }
  /* leaves the value out: shows under the pointer, and stays when it's left out */
  .qa-meta-exclude {
    flex: none;
    opacity: 0;
  }
  .qa-meta-values li:hover .qa-meta-exclude, .qa-meta-exclude:focus-visible, .qa-meta-exclude[aria-pressed="true"] {
    opacity: 1;
  }
  @media (hover: none) {
    .qa-meta-exclude {
      opacity: 1;
    }
  }
  .qa-meta-excluded .qa-facet-name {
    text-decoration: line-through;
    color: ${Colors.RED3};
  }
  .qa-meta-actions {
    display: flex;
    gap: 2px;
  }
  .qa-meta-scale {
    display: flex;
    justify-content: flex-end;
    margin-bottom: 2px;
  }
  .qa-meta-scale .${Classes.BUTTON} {
    min-height: 18px;
    padding: 0 6px;
    font-size: 11px;
  }
  .qa-histogram {
    display: flex;
    align-items: flex-end;
    gap: 1px;
    height: 36px;
  }
  .qa-histogram button {
    flex: 1 1 0;
    min-width: 0;
    padding: 0;
    border: 0;
    border-radius: 1px 1px 0 0;
    background: ${Colors.GRAY4};
    opacity: 0.5;
    cursor: pointer;
  }
  .qa-histogram button.qa-in-range {
    background: ${Colors.BLUE4};
    opacity: 1;
  }
  .qa-histogram button:hover, .qa-histogram button:focus-visible {
    opacity: 0.8;
    outline: 1px solid ${Colors.BLUE3};
  }
  .qa-meta-range .${Classes.SLIDER} {
    min-width: 0;
    margin: 4px 0 2px;
    height: 20px;
  }
  .qa-range-inputs {
    display: flex;
    align-items: center;
    gap: 6px;
    font-size: 12px;
  }
  .qa-range-inputs input {
    width: 100%;
    min-width: 0;
    font-variant-numeric: tabular-nums;
  }
`;

// A number users type: a bound, null when empty, undefined when it's not a number
const parse_bound = text => {
  if (text.trim() === '') return null;
  const n = Number(text.replace(/,/g, ''));
  return Number.isFinite(n) ? n : undefined;
};

// `scale`: 'linear' or 'log' (scale.js), `onScale` changes it
const RangeFacet = ({ facet, range, onRange, scale: scale_name = 'linear', onScale }) => {
  const scale = scale_of(facet, scale_name);
  const from_props = [Math.max(range?.min ?? facet.min, facet.min), Math.min(range?.max ?? facet.max, facet.max)];
  // while dragging: the slider's values, sent when released
  const [drag, setDrag] = useState(null);
  const [lo, hi] = drag ?? from_props;
  const [texts, setTexts] = useState(null);
  const shown_texts = texts ?? [range?.min ?? '', range?.max ?? ''].map(String);
  // the whole extent is no filter
  const send = ([a, b]) => {
    setDrag(null);
    const min = a <= facet.min ? null : a;
    const max = b >= facet.max ? null : b;
    onRange(min === null && max === null ? null : { min, max });
  };
  const send_texts = () => {
    const [min, max] = shown_texts.map(parse_bound);
    setTexts(null);
    if (min === undefined || max === undefined) return;
    if (min !== null && max !== null && min > max) return onRange({ min: max, max: min });
    onRange(min === null && max === null ? null : { min, max });
  };
  const histogram = scale.histogram;
  const peak = Math.max(1, ...histogram.map(b => b.count));
  const range_of = (bin, i) => bin_range(facet, bin, i === histogram.length - 1);
  const bin_words = (bin, i) => {
    const { min, max } = range_of(bin, i);
    return `${min === max ? format_number(min) : `${format_number(min)} to ${format_number(max)}`}: ${bin.count.toLocaleString('en')} input${bin.count === 1 ? '' : 's'}`;
  };
  return <div className="qa-meta-range">
    {can_log(facet) && onScale && <div className="qa-meta-scale">
      <SegmentedControl
        size="small"
        aria-label={`Scale of ${facet.key}`}
        value={scale.kind}
        onValueChange={onScale}
        options={[{ value: 'linear', label: 'Linear' }, { value: 'log', label: 'Log' }]}
      />
    </div>}
    <div className="qa-histogram" role="group" aria-label={`Histogram of ${facet.key}${scale.kind === 'log' ? ', log scale' : ''}`}>
      {histogram.map((bin, i) => {
        const { min, max } = range_of(bin, i);
        const inside = max >= lo && min <= hi;
        return <button
          key={bin.start}
          type="button"
          className={inside ? 'qa-in-range' : undefined}
          style={{ height: bin.count ? `${Math.max(6, (100 * bin.count) / peak)}%` : 1 }}
          title={bin_words(bin, i)}
          aria-label={bin_words(bin, i)}
          onClick={() => onRange(range_of(bin, i))}
        />;
      })}
    </div>
    <RangeSlider
      min={scale.min}
      max={scale.max}
      stepSize={scale.step}
      labelRenderer={false}
      value={[scale.to_position(lo), scale.to_position(hi)]}
      onChange={([a, b]) => setDrag([scale.to_value(a), scale.to_value(b)])}
      onRelease={([a, b]) => send([scale.to_value(a), scale.to_value(b)])}
      handleHtmlProps={{ start: { 'aria-label': `${facet.key} from` }, end: { 'aria-label': `${facet.key} to` } }}
    />
    <form className="qa-range-inputs" onSubmit={event => { event.preventDefault(); send_texts(); }}>
      <input
        className={`${Classes.INPUT} ${Classes.SMALL}`}
        inputMode="decimal"
        aria-label={`${facet.key} at least`}
        placeholder={format_number(facet.min)}
        value={drag ? String(drag[0]) : shown_texts[0]}
        onChange={event => setTexts([event.target.value, shown_texts[1]])}
        onBlur={() => texts && send_texts()}
      />
      <span className={Classes.TEXT_MUTED}>to</span>
      <input
        className={`${Classes.INPUT} ${Classes.SMALL}`}
        inputMode="decimal"
        aria-label={`${facet.key} at most`}
        placeholder={format_number(facet.max)}
        value={drag ? String(drag[1]) : shown_texts[1]}
        onChange={event => setTexts([shown_texts[0], event.target.value])}
        onBlur={() => texts && send_texts()}
      />
      {/* Enter sends the form */}
      <button type="submit" hidden aria-label="Apply the range"/>
      {range && <Button variant="minimal" size="small" icon="cross" aria-label={`Clear the range of ${facet.key}`} title="Clear" onClick={() => onRange(null)}/>}
    </form>
  </div>;
};


// Whether each input has a value of its own (capture ids), and there are more than the server lists: two inputs with a
// value each aren't ids. Both are counted without the key's own filter.
export const is_unique = facet => facet.distinct > facet.values.length && facet.distinct === facet.count;

const values_shown = 5;

// The text box of a key: what people type, that filters the inputs a moment later, unless values are `picked`.
// `words`: the key's filter on text in the URL, '' without
const useTextFilter = (words, picked, onText) => {
  const [search, setSearch] = useState(words);
  const [known, setKnown] = useState(words);
  // what we asked the URL to be: other changes (Clear, the back button, a link) also change the box
  const [asked, setAsked] = useState(words);
  if (words !== known) {
    setKnown(words);
    if (words !== asked) {
      setAsked(words);
      setSearch(words);
    }
  }
  // the ticked values were removed elsewhere (their tag above the grid): text that doesn't filter would be confusing
  const [was_picked, setWasPicked] = useState(picked);
  if (picked !== was_picked) {
    setWasPicked(picked);
    if (!picked && !asked) setSearch(words);
  }
  const timer = useRef(0);
  // the last ones: other filters may change before the text applies
  const latest = useRef({ picked, onText });
  useEffect(() => { latest.current = { picked, onText }; });
  useEffect(() => () => clearTimeout(timer.current), []);
  const ask = value => {
    clearTimeout(timer.current);
    setAsked(value);
  };
  return {
    search,
    onSearch: value => {
      setSearch(value);
      clearTimeout(timer.current);
      timer.current = window.setTimeout(() => {
        if (latest.current.picked) return;
        setAsked(value.trim());
        latest.current.onText(value.trim());
      }, 300);
    },
    // values are ticked instead (the box keeps its text: people tick several), or no more (it filters again)
    onPick: still_picked => ask(still_picked ? '' : search.trim()),
    clear: () => {
      ask('');
      setSearch('');
    },
  };
};

// `selected`: the values kept, `excluded`: those left out, `words`: the text they have (one of the three)
const ValuesFacet = ({ facet, selected, excluded = [], words = '', onToggle, onExclude, onInvert, onText, onClear, project, filters }) => {
  const [all, setAll] = useState(false);
  // the server lists the 20 most common values: more, and users search the others
  const partial = facet.distinct > facet.values.length;
  const searchable = !!words || partial || (facet.type !== 'boolean' && facet.distinct > values_shown);
  const box = useTextFilter(words, selected.length + excluded.length > 0, value => onText(facet.key, value));
  const { search } = box;
  const searched = useDebounced(search.trim(), 250);
  // ticks a value or leaves it out: without any other, the text in the box is the filter again
  const pick = (values, apply) => value => {
    const still_picked = !(values.length === 1 && values[0] === value);
    box.onPick(still_picked);
    if (still_picked || !search.trim()) apply(facet.key, value);
    else onText(facet.key, search.trim());
  };
  const toggle = pick(selected, onToggle);
  const exclude = pick(excluded, onExclude);
  const clear = () => {
    box.clear();
    onClear(facet.key);
  };
  const found = useQuery({ ...metadataValuesQuery(project, filters, facet.key, searched), enabled: !!project && searchable && !!searched });
  const searching = searchable && !!searched;
  const unique = is_unique(facet);
  // numbers in their order (0, 1, 2), not by how many inputs have them
  const by_number = list => facet.type === 'number' ? [...list].sort((a, b) => Number(a.value) - Number(b.value)) : list;
  const listed = by_number(searching ? found.data?.values ?? [] : facet.values);
  const picked = [...selected, ...excluded];
  // the ones picked stay, to remove them (capture ids: the search found them, their count isn't known here)
  const values = searching ? listed : listed.filter((v, i) => (!unique && (all || i < values_shown)) || picked.includes(v.value));
  const missing = searching ? [] : picked.filter(value => !listed.some(v => v.value === value));
  return <>
    {searchable && <InputGroup
      className="qa-meta-search"
      size="small"
      type="search"
      leftIcon="search"
      placeholder={`Text in ${facet.distinct.toLocaleString('en')} values`}
      title={'Every word must be in the value, in any order. -word leaves it out, "two words" keeps them together'}
      maxLength={max_meta_text}
      aria-label={`Search the values of ${facet.key}`}
      value={search}
      onChange={event => box.onSearch(event.target.value)}
      rightElement={searching && found.isFetching ? <Spinner size={14}/> : undefined}
    />}
    <ul className="qa-meta-values">
      {[...values, ...missing.map(value => ({ value, count: unique ? null : 0 }))].map(v => <li key={v.value} className={excluded.includes(v.value) ? 'qa-meta-excluded' : undefined}>
        <Checkbox
          checked={selected.includes(v.value)}
          onChange={() => toggle(v.value)}
          labelElement={<span className="qa-meta-value"><span className="qa-facet-name" title={v.value}>{value_label(facet, v.value)}</span><span className={`qa-facet-count ${Classes.TEXT_MUTED}`}>{v.count?.toLocaleString('en')}</span></span>}
        />
        {!!onExclude && <Button
          className="qa-meta-exclude" variant="minimal" size="small" icon="disable"
          intent={excluded.includes(v.value) ? Intent.DANGER : Intent.NONE}
          aria-pressed={excluded.includes(v.value)}
          aria-label={`Leave out ${facet.key} ${v.value === '' ? 'empty' : v.value}`}
          title={excluded.includes(v.value) ? 'Left out: click to show these inputs again' : 'Leave out the inputs with this value'}
          onClick={() => exclude(v.value)}
        />}
      </li>)}
      {searching && found.isSuccess && listed.length === 0 && <li className={`qa-facet-note ${Classes.TEXT_MUTED}`}>No value has “{searched}”</li>}
      {searching && found.isError && <li className={`qa-facet-note ${Classes.TEXT_MUTED}`}>Couldn't search the values</li>}
      {searching && (found.data?.distinct ?? 0) > listed.length && <li className={`qa-facet-note ${Classes.TEXT_MUTED}`}>
        {unique ? listed.length : `the ${listed.length} most common`} of {found.data.distinct.toLocaleString('en')} matching values
      </li>}
      {!searching && unique && <li className={`qa-facet-note ${Classes.TEXT_MUTED}`}>Each input has its own value: search them above</li>}
      {!searching && !unique && !all && listed.length > values_shown && <li><Button variant="minimal" size="small" text={`${listed.length - values_shown} more`} onClick={() => setAll(true)}/></li>}
      {!searching && !unique && (all || listed.length <= values_shown) && partial && <li className={`qa-facet-note ${Classes.TEXT_MUTED}`}>
        and {(facet.distinct - listed.length).toLocaleString('en')} rarer values: search them above
      </li>}
      {(picked.length > 0 || !!words) && !!onInvert && <li className="qa-meta-actions">
        {picked.length > 0 && <Button variant="minimal" size="small" icon="swap-horizontal" text="Invert" title={excluded.length ? 'Keep only the values left out' : 'Keep every value but the ticked ones'} onClick={() => onInvert(facet.key)}/>}
        <Button variant="minimal" size="small" icon="cross" text="Clear" title={`Remove the filter on ${facet.key}`} onClick={clear}/>
      </li>}
    </ul>
  </>;
};

export const MetadataFacet = ({ facet, filter, onToggle, onExclude, onInvert, onRange, onText, project, filters }) => {
  const kind = facet_kind(facet, filter);
  const filtered = is_range(filter) || is_excluded(filter) || is_text(filter) || !!filter?.length;
  const [open, setOpen] = useState(filtered || facet.distinct <= 12);
  const type = type_of(facet);
  const guessed = guess_scale(facet);
  const chosen = usePrefsStore(state => state.metadataScales?.[project ?? '']?.[facet.key]);
  const setScale = usePrefsStore(state => state.setMetadataScale);
  const scale = can_log(facet) ? chosen ?? guessed : 'linear';
  return <li className="qa-meta-key">
    <button type="button" className="qa-facet-row qa-meta-key-row" aria-expanded={open} onClick={() => setOpen(!open)}>
      <Icon icon={open ? 'chevron-down' : 'chevron-right'} size={12} className={Classes.TEXT_MUTED}/>
      {/* a hint on hover: the type in the name would make it "Numbers iso 6" */}
      <span className="qa-meta-type" title={type.title}><Icon icon={type.icon} size={12} aria-hidden/></span>
      <span className="qa-facet-name" title={facet.key}>{facet.key}</span>
      {is_range(filter) && <Tag minimal round intent={Intent.PRIMARY}>{describe_meta('', filter).trim()}</Tag>}
      {is_excluded(filter) && <Tag minimal round intent={Intent.DANGER} title={describe_meta(facet.key, filter)}>not {filter.not.length}</Tag>}
      {is_text(filter) && <Tag minimal round intent={Intent.PRIMARY} title={describe_meta(facet.key, filter)}>“{filter.text}”</Tag>}
      {Array.isArray(filter) && filtered && <Tag minimal round intent={Intent.PRIMARY}>{filter.length}</Tag>}
      <span className={`qa-facet-count ${Classes.TEXT_MUTED}`} title={`${facet.count.toLocaleString('en')} inputs have it, ${facet.distinct.toLocaleString('en')} values`}>
        {kind === 'range' && facet.histogram?.length ? `${format_number(facet.min)}–${format_number(facet.max)}` : facet.distinct.toLocaleString('en')}
      </span>
    </button>
    {open && (kind === 'range' && !facet.histogram?.length
      // a range on a key that has no numbers among these inputs (other filters, or not only numbers)
      ? <p className={`qa-facet-note ${Classes.TEXT_MUTED}`}>
          {facet.count ? `Not only numbers: the range keeps the inputs whose ${facet.key} is a number in it.` : `No input with these filters has ${facet.key}.`}{' '}
          <Button variant="minimal" size="small" text="Clear" onClick={() => onRange(facet.key, null)}/>
        </p>
      : kind === 'range'
      ? <RangeFacet facet={facet} range={is_range(filter) ? filter : null} onRange={range => onRange(facet.key, range)} scale={scale} onScale={next => setScale(project, facet.key, next, guessed)}/>
      : <ValuesFacet
          facet={facet} selected={Array.isArray(filter) ? filter : []} excluded={is_excluded(filter) ? filter.not : []} words={is_text(filter) ? filter.text : ''}
          onToggle={onToggle} onExclude={onExclude} onInvert={onInvert} onText={onText} onClear={key => onRange(key, null)} project={project} filters={filters}
        />)}
  </li>;
};

export const Metadata = ({ metadata, project, filters, setFilters, loading, docs_root }) => {
  const meta = filters.meta;
  const toggle = (key, value) => setFilters({ meta: stringify_meta(toggle_meta(meta, key, value)) });
  const setRange = (key, range) => setFilters({ meta: stringify_meta(set_meta_range(meta, key, range)) });
  const exclude = (key, value) => setFilters({ meta: stringify_meta(exclude_meta(meta, key, value)) });
  // like the page's search, typing doesn't fill the browser's history
  const setText = (key, words) => setFilters({ meta: stringify_meta(set_meta_text(meta, key, words)) }, { replace: true });
  const invert = key => setFilters({ meta: stringify_meta(invert_meta(meta, key)) });
  const [open, setOpen] = useState(false);
  const meta_count = Object.keys(meta).length;
  if (loading) return null;
  // by name: keys don't move when users filter. Those with one value (every input has it, or none) say so on one line
  const sorted = [...metadata].sort((a, b) => a.key.localeCompare(b.key));
  const useful = sorted.filter(f => f.distinct > 1 || meta[f.key]);
  const constant = sorted.filter(f => f.distinct === 1 && !meta[f.key]);
  return <Section aria-label="Metadata" className={open ? 'qa-meta-open' : undefined}>
    <h2 className={`qa-facet-title ${Classes.TEXT_MUTED}`}>
      Metadata
      {useful.length > 0 && <button type="button" className="qa-meta-toggle" aria-expanded={open} onClick={() => setOpen(!open)}>
        {open ? 'hide' : `${useful.length} key${useful.length === 1 ? '' : 's'}${meta_count ? `, ${meta_count} filtered` : ''}`}
      </button>}
    </h2>
    {metadata.length === 0
      ? <p className={`qa-facet-note ${Classes.TEXT_MUTED}`}>
          These inputs have no metadata. Give them some with <code>qa inputs add</code> or in <code>qaboard.yaml</code>, to filter by it here.{' '}
          <a href={`${docs_root}docs/user-guide/inputs-and-collections#find-inputs`} target="_blank" rel="noopener noreferrer">How</a>
        </p>
      : <ul className="qa-facet-list qa-meta-list">
          {useful.map(facet => <MetadataFacet key={facet.key} facet={facet} filter={meta[facet.key]} onToggle={toggle} onExclude={exclude} onInvert={invert} onRange={setRange} onText={setText} project={project} filters={filters}/>)}
          {constant.map(facet => <li key={facet.key} className={`qa-facet-note ${Classes.TEXT_MUTED}`} title={`${facet.count.toLocaleString('en')} inputs have it`}>
            {facet.key}: <strong>{value_label(facet, facet.values[0]?.value ?? '')}</strong> (all that have it)
          </li>)}
        </ul>}
  </Section>;
};
