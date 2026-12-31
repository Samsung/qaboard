// Run tests / tuning's "Choose the values", as a table: one row per parameter, its values as tags.
// It is one view of the model of the parameters (model.js): it gets the text, edits the model, and writes the text.
import { Fragment, useId, useState } from "react";
import styled from "styled-components";
import { Button, Classes, Icon, InputGroup, Intent, PopoverNext, SegmentedControl, Switch, TagInput, Tooltip } from "@blueprintjs/core";

import { model_from_text, model_to_text, set_combinations, filled_rows, row as make_row } from "./model";
import { typed_value, format_value, split_values, range_values, is_number_text } from "./values";
import { model_from_registers } from "./registers";
import { no_catalog, matching_params, check_row, describe_type, describe_current, describe_partial, describe_source, suggest_values } from "./params";
import { plural } from "../../utils/plural";


const Table = styled.div`
  .qa-params-set { border: 1px solid var(--qa-border); border-radius: 6px; padding: 4px 12px 10px; margin-bottom: 10px; }
  .qa-params-set-title { display: flex; align-items: center; gap: 8px; padding: 6px 0 2px; font-weight: 600; }
  .qa-params-row { display: flex; flex-wrap: wrap; gap: 8px; align-items: flex-start; padding: 8px 0; border-bottom: 1px solid var(--qa-border); }
  .qa-params-row:last-of-type { border-bottom: none; }
  /* two columns: the name and what the project says about it on the left, the values on the right. Long text wraps
     as a paragraph inside its own column */
  .qa-params-left { flex: 0 0 33%; min-width: 220px; display: flex; flex-direction: column; gap: 4px; }
  .qa-params-name { position: relative; }
  .qa-params-suggestions { position: absolute; z-index: 20; top: calc(100% + 4px); left: 0; width: min(560px, 90vw); margin: 0; padding: 4px 0; list-style: none;
    background: var(--qa-surface, #fff); border: 1px solid var(--qa-border); border-radius: 4px; box-shadow: 0 8px 24px rgba(17, 20, 24, 0.18); max-height: 340px; overflow: auto; }
  .qa-params-suggestions [role="option"] { padding: 6px 10px; cursor: pointer; display: grid; grid-template-columns: minmax(0, 1fr) auto; gap: 0 12px; font-size: 13px; }
  .qa-params-suggestions [aria-selected="true"] { background: var(--qa-hover, rgba(45, 114, 210, 0.1)); }
  .qa-params-suggestions .qa-params-suggestion-key { font-family: var(--bp-font-family-monospace, monospace); font-weight: 600; overflow: hidden; text-overflow: ellipsis; }
  .qa-params-suggestions .qa-params-suggestion-detail { grid-column: 1 / -1; font-size: 12px; }
  .qa-params-suggestions .qa-params-suggestion-warning { color: var(--qa-text-warning, #935610); }
  .qa-params-suggestions .qa-params-more { padding: 6px 10px; font-size: 12px; }
  .qa-params-about { font-size: 12px; }
  .qa-params-name input { font-family: var(--bp-font-family-monospace, monospace); }
  .qa-params-values { flex: 1; min-width: min(260px, 100%); }
  .qa-params-count { flex: none; width: 70px; line-height: 30px; font-size: 12px; text-align: right; font-variant-numeric: tabular-nums; }
  /* the row tools keep their width whether or not the range icon is there, so the values' box doesn't change size */
  .qa-params-tools { flex: none; display: inline-flex; align-items: center; gap: 2px; width: 64px; justify-content: flex-end; }
  .qa-params-hint { font-size: 12px; display: flex; align-items: center; gap: 6px; }
  .qa-params-sep { font-weight: 700; font-size: 16px; line-height: 1; color: var(--qa-text, #404854); }
  .qa-params-suggested { flex-basis: 100%; display: flex; flex-wrap: wrap; align-items: center; gap: 4px; font-size: 12px; }
  .qa-params-suggested button { min-height: 20px; height: 20px; padding: 0 7px; font-size: 11px; border-radius: 10px; }
  .qa-params-error { color: var(--qa-text-danger); }
  .qa-params-warning { color: var(--qa-text-warning); }
  .qa-params-then { text-align: center; font-size: 12px; margin: -4px 0 6px; }
  .qa-params-actions { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }
  @media (max-width: 700px) { .qa-params-left { flex-basis: 100%; } }
`;

const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);
const unique = values => values.filter((value, index) => values.findIndex(other => same(other, value)) === index);

const number = text => is_number_text(text) ? Number(text) : NaN;


// "From 0 to 1, 5 values": fills a row with evenly spaced values. With the project's parameter, From and To
// start at its min and max instead of 0 and 1.
const RangeForm = ({ row, param, onApply }) => {
  const id = useId();
  const numbers = row.values.filter(v => typeof v === 'number');
  const [from, setFrom] = useState(numbers.length ? String(Math.min(...numbers)) : param?.min !== undefined ? String(param.min) : '0');
  const [to, setTo] = useState(numbers.length > 1 ? String(Math.max(...numbers)) : param?.max !== undefined ? String(param.max) : '1');
  const [count, setCount] = useState('5');
  const [scale, setScale] = useState('linear');
  // whole numbers by default for the parameters the project says are Integers: decimals there would be refused
  const [integer, setInteger] = useState(param?.type === 'Integer');
  const range = range_values({ from: number(from), to: number(to), count: /^\d+$/.test(count.trim()) ? Number(count) : NaN, scale, integer });
  const field = (label, value, onChange, width = 90) => <label style={{ display: 'flex', flexDirection: 'column', gap: 2, fontSize: 12 }}>
    <span className={Classes.TEXT_MUTED}>{label}</span>
    <InputGroup value={value} onChange={e => onChange(e.target.value)} style={{ width }} inputMode="decimal" aria-label={label}/>
  </label>;
  return <div style={{ padding: 14, width: 340 }} data-testid="parameters-range">
    <div style={{ fontWeight: 600, marginBottom: 8 }}>Evenly spaced values</div>
    <div style={{ display: 'flex', gap: 10, alignItems: 'flex-end', marginBottom: 10 }}>
      {field('From', from, setFrom)}
      {field('To', to, setTo)}
      {field('How many', count, setCount, 80)}
    </div>
    <div style={{ display: 'flex', gap: 14, alignItems: 'center', marginBottom: 10 }}>
      <SegmentedControl
        size="small"
        aria-label="Spacing"
        options={[{ label: 'Linear', value: 'linear' }, { label: 'Log', value: 'log' }]}
        value={scale}
        onValueChange={setScale}
      />
      <Tooltip content={param?.type === 'Integer' ? 'The project says this parameter is an Integer: its values are whole numbers.' : 'Round the values to whole numbers'} hoverOpenDelay={400}>
        <Switch id={`${id}-integer`} label="Whole numbers" checked={integer} disabled={param?.type === 'Integer'} onChange={e => setInteger(e.target.checked)} style={{ margin: 0 }}/>
      </Tooltip>
    </div>
    <div className={Classes.TEXT_MUTED} style={{ fontSize: 12, minHeight: 34, marginBottom: 10, overflowWrap: 'anywhere' }} data-testid="parameters-range-preview">
      {range.error ?? (range.values.length > 12
        ? `${range.values.slice(0, 6).join(', ')} … ${range.values.slice(-3).join(', ')} (${range.values.length} values)`
        : range.values.join(', '))}
      {scale === 'log' && !range.error && <div>As many values between 0.001 and 0.01 as between 0.01 and 0.1.</div>}
    </div>
    <div style={{ display: 'flex', gap: 8, justifyContent: 'flex-end' }}>
      {row.values.length > 0 && <Button className={Classes.POPOVER_DISMISS} text="Add to its values" disabled={!!range.error} onClick={() => onApply(unique([...row.values, ...range.values]))}/>}
      <Button className={Classes.POPOVER_DISMISS} intent={Intent.PRIMARY} text={row.values.length > 0 ? 'Replace its values' : 'Use these values'} disabled={!!range.error} onClick={() => onApply(range.values)}/>
    </div>
  </div>;
};


const MAX_SUGGESTIONS = 8;

// The name of a parameter, with the project's parameters as suggestions (params.js): type, range, current value
const NameField = ({ value, onChange, onPaste, catalog, intent, list }) => {
  const listbox = useId();
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(0);
  // Tab leaves the field with the name as typed (the code may read parameters it doesn't describe), unless the arrows chose one
  const [chosen, setChosen] = useState(false);
  const matching = open ? matching_params(catalog, value, Infinity) : [];
  const exact = matching.length === 1 && matching[0].key === value.trim();
  const shown = exact ? [] : matching.slice(0, MAX_SUGGESTIONS);
  const change = (text, is_open) => {
    onChange(text);
    setOpen(is_open);
    setActive(0);
    setChosen(false);
  };
  const pick = key => change(key, false);
  const onKeyDown = e => {
    if (!shown.length) {
      if (e.key === 'ArrowDown') setOpen(true);
      return;
    }
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault();
      const next = (active + (e.key === 'ArrowDown' ? 1 : shown.length - 1)) % shown.length;
      setActive(next);
      setChosen(true);
      document.getElementById(`${listbox}-${next}`)?.scrollIntoView?.({ block: 'nearest' });
    } else if (e.key === 'Enter' || (e.key === 'Tab' && chosen)) {
      if (e.key === 'Enter') e.preventDefault();
      pick(shown[Math.min(active, shown.length - 1)].key);
    } else if (e.key === 'Escape') {
      setOpen(false);
    }
  };
  return <div className="qa-params-name">
    <InputGroup
      aria-label="Parameter name"
      placeholder={catalog.available ? 'Parameter name (type to search)' : 'Parameter name, e.g. threshold'}
      value={value}
      list={catalog.available ? undefined : list}
      intent={intent}
      role={catalog.available ? 'combobox' : undefined}
      aria-expanded={catalog.available ? shown.length > 0 : undefined}
      aria-controls={catalog.available ? listbox : undefined}
      aria-autocomplete={catalog.available ? 'list' : undefined}
      aria-activedescendant={shown.length > 0 ? `${listbox}-${active}` : undefined}
      onChange={e => change(e.target.value, true)}
      onFocus={() => setOpen(true)}
      onBlur={() => setOpen(false)}
      onKeyDown={onKeyDown}
      onPaste={onPaste}
      autoComplete="off"
    />
    {shown.length > 0 && <div className="qa-params-suggestions" id={listbox} role="listbox" aria-label="The project's parameters" data-testid="parameters-suggestions">
      {shown.map((p, index) => <div
        key={p.key}
        id={`${listbox}-${index}`}
        role="option"
        tabIndex={-1}
        aria-selected={index === active}
        onMouseDown={e => { e.preventDefault(); pick(p.key); }}
        onMouseEnter={() => setActive(index)}
      >
        <span className="qa-params-suggestion-key">{p.key}</span>
        <span className={Classes.TEXT_MUTED}>{describe_type(p)}</span>
        <span className={`qa-params-suggestion-detail ${Classes.TEXT_MUTED}`}>
          {describe_current(p)}{p.description && <> <span className="qa-params-sep">·</span> “{p.description}”</>}
        </span>
        {p.partial && <span className="qa-params-suggestion-detail qa-params-suggestion-warning">{describe_partial(p, catalog.total_tests)}</span>}
      </div>)}
      {matching.length > shown.length && <div className={`qa-params-more ${Classes.TEXT_MUTED}`}>{plural(matching.length - shown.length, 'more parameter')}: type more of the name</div>}
    </div>}
  </div>;
};

// What the project says about a row's parameter, under it: its type and range, current values, where they come from.
// The facts are one sentence with a real "·" between them: with only a CSS gap, reading or copying runs them together.
const ParameterAbout = ({ checked, catalog, onRename }) => {
  if (!checked) return null;
  if (checked.unknown) return <div className="qa-params-hint qa-params-warning" data-testid="parameters-unknown">
    <Icon icon="warning-sign" size={12}/> The tests you chose don't describe this parameter. Your code may still read it.
    {checked.suggestion && <> Did you mean <Button variant="minimal" size="small" intent={Intent.PRIMARY} onClick={() => onRename(checked.suggestion)}><code>{checked.suggestion}</code></Button>?</>}
  </div>;
  const { param, errors } = checked;
  const source = describe_source(param);
  const facts = [
    describe_type(param),
    describe_current(param),
    source && <span key="source" title={source.full !== source.short ? source.full : undefined}>from {source.short}</span>,
    param.structural && 'structural: changing it changes which parameters exist',
    param.description && `“${param.description}”`,
  ].filter(Boolean);
  return <>
    <div className={`qa-params-about ${Classes.TEXT_MUTED}`} data-testid="parameters-about">
      {facts.map((fact, index) => <Fragment key={index}>{index > 0 && <> <span className="qa-params-sep">·</span> </>}{fact}</Fragment>)}
    </div>
    {param.partial && <div className="qa-params-hint qa-params-warning" data-testid="parameters-partial">
      <Icon icon="warning-sign" size={12}/> {describe_partial(param, catalog.total_tests)}. The others run with each of its values too.
    </div>}
    {errors.length > 0 && <div className="qa-params-hint qa-params-error" data-testid="parameters-refused">
      <Icon icon="error" size={12}/> {errors[0].error}{errors.length > 1 && ` (and ${errors.length - 1} more)`}. {param.readonly ? 'Remove this row' : 'Change it'} to start.
    </div>}
  </>;
};


// Rows need an id that stays when people rename them, for React and the focus
let last_id = 0;
const with_ids = sets => sets.map(rows => ({ id: ++last_id, rows: rows.map(r => ({ ...r, id: ++last_id })) }));
const to_model = sets => ({ sets: sets.map(set => set.rows.map(({ id: _id, ...r }) => r)) });
const empty_row = () => ({ ...make_row(), id: ++last_id });
// a set without rows shows one empty row to fill in, on entering the page and when the text changes elsewhere
const with_default_rows = sets => sets.map(set => set.rows.length ? set : { ...set, rows: [empty_row()] });

// Pasted in a name: JSON ({"a": [1, 2]}, or `"a": [1, 2],` lines), or register lines (registers.js)
const pasted_rows = text => {
  if (!text || (!text.includes('\n') && !text.includes('=') && !text.includes(':'))) return null;
  for (const candidate of [text, `{${text.trim().replace(/,\s*$/, '')}}`]) {
    const model = model_from_text(candidate);
    if (model.sets && filled_rows(model.sets[0] ?? []).length > 0 && model.sets.length === 1) return model.sets[0];
  }
  return model_from_registers(text)?.sets[0] ?? null;
};

/**
 * The parameters and the values to try, as a table.
 * `value` is the text, `onChange` gets the new text. `known`: names to suggest. `catalog`: the parameters the project
 * describes (params.js), suggested with their type, range and current values, and checked. Render it only for text the
 * table can show (model_from_text(value).sets).
 */
export const ParametersTable = ({ value, onChange, known = [], catalog = no_catalog }) => {
  const id = useId();
  // rows being written (no name, no values yet) are not in the text: we keep them here
  const [state, setState] = useState(() => ({ text: value, sets: with_default_rows(with_ids(model_from_text(value).sets ?? [[]])) }));
  // what the last values typed in a row read as, when something looks wrong: {[row id]: [{text, error}]}
  const [typed_errors, setTypedErrors] = useState({});
  let sets = state.sets;
  if (value !== state.text) {
    // the text changed elsewhere: the editor, "Start from a previous batch"...
    sets = with_default_rows(with_ids(model_from_text(value).sets ?? [[]]));
    setState({ text: value, sets });
  }
  const commit = next => {
    const text = model_to_text(to_model(next));
    setState({ text, sets: next });
    if (text !== value) onChange(text);
  };
  const changeSet = (set_id, rows) => commit(sets.map(set => set.id === set_id ? { ...set, rows } : set));
  const several = sets.length > 1;
  // sets without a parameter that has a name and values are not in the text: they don't run
  const filled = sets.map(set => filled_rows(set.rows).length > 0);
  const combinations = sets.map(set => set_combinations(set.rows));
  const total = combinations.reduce((sum, n, index) => sum + (filled[index] ? n : 0), 0);
  const n_parameters = new Set(sets.flatMap(set => filled_rows(set.rows).map(r => r.key.trim()))).size;

  return <Table data-testid="parameters-table">
    {sets.map((set, set_index) => {
      const keys = set.rows.map(r => r.key.trim());
      const changeRow = (row_id, changes) => changeSet(set.id, set.rows.map(r => r.id === row_id ? { ...r, ...changes } : r));
      // several parameters at once
      const paste = (row_id, event) => {
        const pasted = pasted_rows(event.clipboardData?.getData('text') ?? '');
        if (!pasted) return;
        event.preventDefault();
        const rows = set.rows.filter(r => r.id !== row_id || r.key.trim() || r.values.length > 0);
        for (const parameter of pasted) {
          const existing = rows.findIndex(r => r.key.trim() === parameter.key);
          if (existing >= 0) rows[existing] = { ...rows[existing], values: parameter.values };
          else rows.push({ ...parameter, id: ++last_id });
        }
        changeSet(set.id, rows);
      };
      const typeValues = (r, texts) => {
        // the project's checks show under the row (ParameterAbout): here, only what doesn't read as a value
        const read = texts.flatMap(text => split_values(String(text))).map(text => ({ text, ...typed_value(text, catalog.params.get(r.key.trim())) }));
        setTypedErrors(errors => ({ ...errors, [r.id]: read.filter(v => v.error && v.text !== '') }));
        changeRow(r.id, { values: unique(read.filter(v => v.text !== '').map(v => v.value)) });
      };
      return <div key={set.id}>
        {several && set_index > 0 && <div className={`qa-params-then ${Classes.TEXT_MUTED}`}>and also</div>}
        <div className={several ? 'qa-params-set' : undefined} data-testid={`parameters-set-${set_index}`} role="group" aria-label={several ? `Set ${set_index + 1}` : 'Parameters'}>
          {several && <div className="qa-params-set-title">
            <span>Set {set_index + 1}</span>
            <span className={Classes.TEXT_MUTED} style={{ fontWeight: 400, fontSize: 12 }}>{filled[set_index] ? plural(combinations[set_index], 'combination') : 'empty: not counted'}</span>
            <Button variant="minimal" size="small" icon="trash" aria-label={`Remove set ${set_index + 1}`} style={{ marginLeft: 'auto' }} onClick={() => commit(sets.filter(other => other.id !== set.id))}/>
          </div>}
          {set.rows.length === 0 && <p className={Classes.TEXT_MUTED} style={{ margin: '8px 0' }}>
            {several ? 'No parameter yet.' : <>No parameter: the tests run once, as they are. Add one to try other values, or paste lines like <code>block.gain=4</code> (or JSON) in its name to add several.</>}
          </p>}
          {set.rows.map((r, row_index) => {
            const key = r.key.trim();
            const duplicate = !!key && keys.indexOf(key) !== row_index;
            const errors = (typed_errors[r.id] ?? []).filter(e => r.values.some(v => same(v, e.value)));
            const checked = duplicate ? null : check_row(catalog, key, r.values);
            // those not chosen yet
            const suggested = suggest_values(checked?.param).filter(v => !r.values.some(chosen => same(chosen, v)));
            return <div className="qa-params-row" key={r.id} data-testid={`parameters-row-${set_index}-${row_index}`}>
              <div className="qa-params-left">
                <NameField
                  value={r.key}
                  catalog={catalog}
                  list={`${id}-known`}
                  intent={duplicate || checked?.errors.length ? Intent.DANGER : checked?.unknown ? Intent.WARNING : undefined}
                  onChange={key => changeRow(r.id, { key })}
                  onPaste={e => paste(r.id, e)}
                />
                {duplicate
                  ? <div className="qa-params-hint qa-params-error"><Icon icon="error" size={12}/> {key} is listed twice{several ? ' in this set' : ''}: only the last row counts.</div>
                  : errors.length > 0
                    ? <div className="qa-params-hint qa-params-warning" data-testid="parameters-value-error"><Icon icon="warning-sign" size={12}/> <code>{errors[0].text}</code>: {errors[0].error}.</div>
                    : checked && (checked.unknown || checked.param)
                      ? <ParameterAbout checked={checked} catalog={catalog} onRename={name => changeRow(r.id, { key: name })}/>
                      : !key
                        ? <div className={`qa-params-hint ${Classes.TEXT_MUTED}`}><Icon icon="edit" size={12}/> <span>Name it as your code reads it, e.g. <code>threshold</code>. Not counted without a name.</span></div>
                        : r.values.length === 0
                          ? <div className={`qa-params-hint ${Classes.TEXT_MUTED}`}><Icon icon="edit" size={12}/> Add the values to try: not counted without one.</div>
                          : r.values.length === 1 && <div className={`qa-params-hint ${Classes.TEXT_MUTED}`}><Icon icon="pin" size={12}/> One value: every run uses it.</div>}
              </div>
              {/* pasted lists of values, matrices with a row per line: the input would drop the new lines */}
              <div className="qa-params-values" onPasteCapture={e => {
                const text = e.clipboardData?.getData('text') ?? '';
                if (!/[\n\r,;]/.test(text)) return;
                e.preventDefault();
                typeValues(r, [...r.values.map(format_value), text]);
              }}>
              <TagInput
                inputProps={{ 'aria-label': `Values to try${key ? ` for ${key}` : ''}` }}
                placeholder="Values to try: 1, 2, 3"
                values={r.values.map(format_value)}
                onChange={texts => typeValues(r, texts)}
                separator={false}
                addOnBlur
                tagProps={tag => ({ minimal: true, intent: checked?.errors.some(e => format_value(e.value) === tag) ? Intent.DANGER : undefined })}
                intent={checked?.errors.length ? Intent.DANGER : errors.length ? Intent.WARNING : undefined}
              />
              {/* the values the project starts from (params.js): a click adds one, the current ones first */}
              {suggested.length > 0 &&
                <div className="qa-params-suggested" data-testid={`parameters-suggested-values-${set_index}-${row_index}`}>
                  <span className={Classes.TEXT_MUTED}>Suggestions:</span>
                  {suggested.map(v => {
                    const text = format_value(v);
                    const is_current = checked.param.values.some(c => same(c.value, v));
                    return <Button key={text} variant="outlined" size="small" title={is_current ? 'The value the project starts from' : undefined}
                      onClick={e => {
                        // (the button goes away)
                        e.currentTarget.closest('.qa-params-values')?.querySelector('input')?.focus();
                        typeValues(r, [...r.values.map(format_value), text]);
                      }}>{text}</Button>;
                  })}
                </div>}
              </div>
              <span className={`qa-params-count ${Classes.TEXT_MUTED}`}>{r.values.length > 0 && plural(r.values.length, 'value')}</span>
              <span className="qa-params-tools">
                {/* evenly spaced values for numbers: those the project says are Integer or Real, and names it says
                    nothing about; not for matrices, read-only ones, String, Bool or Categorical. The slot keeps its width either way. */}
                {(!checked?.param || (['Integer', 'Real'].includes(checked.param.type) && !checked.param.shape?.length && !checked.param.readonly)) && <PopoverNext placement="bottom-end" content={<RangeForm row={r} param={checked?.param} onApply={values => changeRow(r.id, { values })}/>}>
                  <Tooltip content="Evenly spaced values: from, to, how many" hoverOpenDelay={400}>
                    <Button variant="minimal" icon="array-numeric" aria-label={`Evenly spaced values${key ? ` for ${key}` : ''}`}/>
                  </Tooltip>
                </PopoverNext>}
                <Button variant="minimal" icon="trash" aria-label={`Remove ${key || 'this parameter'}`} onClick={() => changeSet(set.id, set.rows.filter(other => other.id !== r.id))}/>
              </span>
            </div>;
          })}
          <Button icon="add" text="Add a parameter" size={several ? 'small' : undefined} onClick={() => changeSet(set.id, [...set.rows, empty_row()])} style={{ marginTop: 8 }} data-testid={`parameters-add-${set_index}`}/>
        </div>
      </div>;
    })}
    <datalist id={`${id}-known`}>{known.map(name => <option key={name} value={name}>{name}</option>)}</datalist>
    <div className="qa-params-actions" style={{ marginTop: 10 }}>
      <Tooltip
        content={<div style={{ maxWidth: 320 }}>Within a set, every combination of the values runs. Add a set for values that go together, like a low and a high threshold that only make sense in pairs: sets run one after the other.</div>}
        hoverOpenDelay={300}
      >
        <Button variant="minimal" icon="add-to-artifact" text="Add a set of values that go together" onClick={() => commit([...sets, { id: ++last_id, rows: [empty_row()] }])} data-testid="parameters-add-set"/>
      </Tooltip>
      <span className={Classes.TEXT_MUTED} style={{ marginLeft: 'auto', fontSize: 12 }} data-testid="parameters-summary" aria-live="polite">
        {n_parameters === 0
          ? 'No tuning'
          : <>Tuning {plural(n_parameters, 'parameter')}, <strong>{plural(total, 'combination')}</strong>{filled.filter(Boolean).length > 1 && ` in ${filled.filter(Boolean).length} sets`}</>}
      </span>
    </div>
  </Table>;
};

export default ParametersTable;
