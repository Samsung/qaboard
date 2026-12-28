// One project rule, for owners: the metric, what is checked and the limit, then what the rule does in a sentence, what looks
// wrong with it, and its options when they're open. The sentence says the options too: folded, nothing is hidden.
import { useId, useState } from "react";
import { Button, Classes, HTMLSelect, InputGroup, Tag } from "@blueprintjs/core";

import { MetricInput } from "./MetricInput";
import { matched_metrics, rule_problems } from "./quality";
import { aggregate_choices, check_text, has_aggregate, has_option, is_change_kind, options_count, options_texts, rule_sentence } from "./rules";
import styles from "./RuleEditor.module.css";


const kinds_all = ['max_regression', 'max_change', 'min', 'max'];
const kinds_per_test = ['per_test_max_regression', 'per_test_max_change', 'per_test_min', 'per_test_max'];

// Which runs the rule checks
const scope_fields = [
  { field: 'batch', label: 'Only the batches', placeholder: 'e.g. perf, unit-*' },
  { field: 'label', label: 'Only the labels', placeholder: 'e.g. nightly' },
  { field: 'input', label: 'Only the inputs', placeholder: 'e.g. metals/*' },
  { field: 'configuration', label: 'Only the configurations', placeholder: 'e.g. low-light' },
  { field: 'platform', label: 'Only the platforms', placeholder: 'e.g. jetson-*' },
];

// The choices of a select, with the one a newer server saved
const with_value = (choices, value) => choices.some(choice => choice.value === value) ? choices : [...choices, { value, label: value }];

const Options = ({ id, row, onChange }) => {
  const text = (field, label, placeholder) => <div key={field}>
    <label htmlFor={`${id}-${field}`}>{label}</label>
    <InputGroup id={`${id}-${field}`} placeholder={placeholder} value={row[field]} onChange={e => onChange({ [field]: e.target.value })} autoCapitalize="off" spellCheck={false}/>
  </div>;
  const select = (field, label, choices) => <div key={field}>
    <label htmlFor={`${id}-${field}`}>{label}</label>
    <HTMLSelect id={`${id}-${field}`} fill value={row[field]} onChange={e => onChange({ [field]: e.target.value })} options={with_value(choices, row[field])}/>
  </div>;
  return <div id={id} className={styles.options} role="group" aria-label="Options">
    <div className={styles.fields}>
      {has_option('allowed_tests', row.kind) && text('allowed_tests', 'Tests that may be over', 'none, e.g. 2 or 5%')}
      {has_option('reference', row.kind) && text('reference', 'Compare with', "the gate's reference")}
      {select('missing_values', is_change_kind(row.kind) ? 'When a test stops returning it' : 'When a test ends NaN or infinite', [{ value: 'fail', label: "The rule isn't met" }, { value: 'ignore', label: "That's fine" }])}
      {select('on_fail', "When the rule isn't met", [{ value: 'fail', label: 'Fail the gate' }, { value: 'warn', label: 'Only warn' }])}
    </div>
    {has_option('reference', row.kind) && <p className={styles.hint}>Compare with another branch, shared milestone or commit, e.g. <code>last-release</code>.</p>}
    <p className={`${styles.hint} ${styles.scopesHint}`}>To check only some runs, give names or patterns, separated by commas:</p>
    <div className={`${styles.fields} ${styles.scopes}`}>
      {scope_fields.map(({ field, label, placeholder }) => text(field, label, placeholder))}
    </div>
  </div>;
};


// row: see form_from_gate. known: known_metrics(), null while they load
export const RuleEditor = ({ row, name, known, onChange, onRemove }) => {
  const id = useId();
  // while a name is being typed, it isn't one that no run returned
  const [typing, setTyping] = useState(false);
  const remove = <Button className={styles.remove} variant="minimal" icon="cross" aria-label="Remove the rule" onClick={onRemove}/>;
  if (row.kept)
    return <div role="group" aria-label={name} className={`${styles.rule} ${styles.kept}`}>
      <p className={styles.sentence}>
        <code>{JSON.stringify(row.kept)}</code><br/>
        This page is older than this rule, and can't change it. It's saved as it is.
      </p>
      {remove}
    </div>;

  const problems = rule_problems(row, typing ? null : known);
  const matched = known ? matched_metrics(row, known).filter(({ metrics }) => metrics.length > 0) : [];
  const count = options_count(row);
  const unknown = options_texts({ kind: row.kind, unknown: row.unknown });
  return <div role="group" aria-label={name} className={styles.rule}>
    <div className={styles.line}>
      <MetricInput className={styles.metric} row={row} known={known} onChange={metric => { setTyping(true); onChange({ metric }); }} onDone={() => setTyping(false)} aria-describedby={problems.length > 0 ? `${id}-problems` : undefined}/>
      <HTMLSelect className={styles.check} aria-label="Check" fill value={row.kind} onChange={e => onChange({ kind: e.target.value })}>
        <optgroup label="All the runs together">
          {kinds_all.map(kind => <option key={kind} value={kind}>{check_text(kind, row.aggregate)}</option>)}
        </optgroup>
        <optgroup label="Each run on its own">
          {kinds_per_test.map(kind => <option key={kind} value={kind}>{check_text(kind)}</option>)}
        </optgroup>
      </HTMLSelect>
      <InputGroup
        className={`${styles.limit} qa-rule-limit`}
        aria-label="Limit"
        aria-describedby={`${id}-sentence`}
        placeholder={is_change_kind(row.kind) ? "5% or 1 dB" : "0.42"}
        value={row.limit}
        onChange={e => onChange({ limit: e.target.value })}
      />
      {/* each test is checked: nothing to aggregate */}
      {has_aggregate(row.kind) && <HTMLSelect
        className={styles.aggregate}
        aria-label="Aggregate"
        title="How the tests' values are aggregated"
        fill
        value={row.aggregate}
        onChange={e => onChange({ aggregate: e.target.value })}
        options={aggregate_choices(row.aggregate)}
      />}
      <Button
        className={styles.optionsButton}
        variant="minimal"
        endIcon={row.options_open ? "chevron-up" : "chevron-down"}
        aria-expanded={!!row.options_open}
        aria-controls={row.options_open ? `${id}-options` : undefined}
        aria-label={count > 0 ? `Options, ${count} set` : 'Options'}
        onClick={() => onChange({ options_open: !row.options_open })}
      >
        Options{count > 0 && <Tag minimal round style={{ marginLeft: 6 }}>{count}</Tag>}
      </Button>
      {remove}
    </div>
    <p className={styles.sentence} id={`${id}-sentence`}>{rule_sentence(row, known?.info_of)}</p>
    {matched.map(({ pattern, metrics }) => <p key={pattern} className={styles.matched}>
      <code>{pattern}</code>: {metrics.slice(0, 5).join(', ')}{metrics.length > 5 && ` and ${metrics.length - 5} more`}
    </p>)}
    {unknown.length > 0 && <p className={styles.matched}>Kept as it is, from a newer version: <code className={Classes.TEXT_MUTED}>{unknown.join(', ')}</code></p>}
    {problems.length > 0 && <ul className={styles.problems} id={`${id}-problems`}>{problems.map(problem => <li key={problem}>{problem}</li>)}</ul>}
    {row.options_open && <Options id={`${id}-options`} row={row} onChange={onChange}/>}
  </div>;
};
