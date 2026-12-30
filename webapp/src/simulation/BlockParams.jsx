// A block's parameters: a row each, with the control its type calls for. Values are checked as people type
// (components/tuning/values.js), like in Run tests / tuning.
import { useId, useState } from "react";
import { Button } from "@blueprintjs/core";

import { check_value, format_value, is_number_text, parse_value } from "../components/tuning/values";
import { describe_source, describe_type } from "../components/tuning/params";
import { param_label } from "./chain";
import { MatrixTable, fits_table, size_label } from "./MatrixTable";
import { PixelSign } from "./PixelIcons";

const text_of = value => typeof value === 'string' ? value : format_value(value);

// A text field that keeps what people type ("1.", "-") while it has the focus
const TextInput = ({ value, onChange, read, ...props }) => {
  const [draft, setDraft] = useState(null);
  return <input
    type="text"
    spellCheck={false}
    value={draft ?? text_of(value)}
    onChange={event => {
      setDraft(event.target.value);
      onChange(read(event.target.value));
    }}
    onBlur={() => setDraft(null)}
    {...props}
  />;
};
const read_number = text => is_number_text(text) ? Number(text) : text;
const read_json = text => parse_value(text).value;

// The values of a whole number, when there are few enough to mark each on the slider
const most_ticks = 20;
const ticks_of = ({ type, min, max }) => type === 'Integer' && Number.isInteger(min) && Number.isInteger(max) && max - min <= most_ticks ? max - min + 1 : 0;

const Control = ({ id, param, value, error, onChange }) => {
  const { type, min, max, categories, shape, readonly } = param;
  const common = { id, disabled: readonly, 'aria-invalid': !!error };
  if (fits_table(param, value)) return <MatrixTable param={param} label={param_label(param)} value={value} readonly={readonly} onChange={onChange}/>;
  if (shape?.length) return <TextInput {...common} className="text" value={value} read={read_json} onChange={onChange}/>;
  if (type === 'Bool') return <input {...common} type="checkbox" checked={value === true} onChange={event => onChange(event.target.checked)}/>;
  if (type === 'Categorical' && categories?.length) {
    const known = categories.findIndex(c => c === value || String(c) === String(value));
    return <select {...common} value={known} onChange={event => onChange(categories[Number(event.target.value)])}>
      {known < 0 && <option value={-1} disabled>{text_of(value)}</option>}
      {categories.map((category, index) => <option key={index} value={index}>{String(category)}</option>)}
    </select>;
  }
  if (type === 'Integer' || type === 'Real') {
    const has_range = min !== undefined && max !== undefined && max > min;
    return <>
      <TextInput {...common} inputMode="decimal" className="number" value={value} read={read_number} onChange={onChange}/>
      {has_range && <span className="qa-sim-slider">
        {ticks_of(param) > 0 && <span className="qa-sim-ticks" aria-hidden>{Array.from({ length: ticks_of(param) }, (_, i) => <i key={i}/>)}</span>}
        <input
          type="range"
          aria-label={`${param_label(param)}, slider`}
          disabled={readonly}
          min={min}
          max={max}
          step={type === 'Integer' ? 1 : (max - min) / 200}
          value={typeof value === 'number' ? value : min}
          onChange={event => onChange(Number(Number(event.target.value).toPrecision(6)))}
        />
      </span>}
    </>;
  }
  // (text stays text: "1.0" isn't the number 1)
  return <TextInput {...common} className="text" value={value} read={type === 'String' ? String : read_json} onChange={onChange}/>;
};

const ParamRow = ({ param, value, original, edited, onChange, onReset }) => {
  const id = useId();
  const error = param.readonly ? null : check_value(value, param);
  const source = describe_source(param);
  const title = [param.key, param.description, describe_type(param), source && `From ${source.full}`].filter(Boolean).join('\n');
  return <div className="qa-sim-param" data-edited={edited || undefined} data-param={param.key}>
    <label htmlFor={id} title={title}>{param_label(param)}{fits_table(param, value) && size_label(param) && <small>{size_label(param)}</small>}</label>
    <div className="qa-sim-control">
      <Control id={id} param={param} value={value} error={error} onChange={onChange}/>
      {/* (its room is always there: the fields don't move when people change them) */}
      <span className="qa-sim-star">{edited && <PixelSign name="star"/>}</span>
    </div>
    {edited ? <Button size="small" variant="minimal" icon="undo" aria-label={`Back to ${text_of(original)}`} title={`Back to ${text_of(original)}, as in the run`} onClick={onReset}/> : <span/>}
    {error && <div className="error" role="alert">{error}</div>}
  </div>;
};

export const BlockParams = ({ block, values, originals, edits, onEdit, onReset }) => {
  if (!block.sections.length) return <p className="qa-sim-note">This block has no parameters.</p>;
  return block.sections.map(section => <div key={section.name}>
    {section.name && <div className="qa-sim-section">{section.name}</div>}
    {section.params.map(param => <ParamRow
      key={param.key}
      param={param}
      value={values[param.key]}
      original={originals[param.key]}
      edited={param.key in edits}
      onChange={value => onEdit(param.key, value)}
      onReset={() => onReset(param.key)}
    />)}
  </div>);
};
