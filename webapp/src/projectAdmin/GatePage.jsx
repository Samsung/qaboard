// /<project>/admin/gate, "Quality": what the project measures (MetricsTable.jsx, docs/rfcs/metrics.md), and the rules its
// quality gate holds every commit to (docs/rfcs/project-admin.md).
// Everyone who sees the project reads them: the gate: section of the reference branch's qaboard.yaml, and the project
// rules. Owners (and admins) edit the project rules: `qa gate` checks them on top of the commit's own, and no commit
// can change them.
import { useEffect, useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Button, Classes, FormGroup, HTMLTable, InputGroup, Intent, Radio, RadioGroup,
} from "@blueprintjs/core";
import { DateTime } from "luxon";
import { formatDateTime } from '../utils/dates';
import styled from "styled-components";

import { useSelected } from "../selection";
import { useSiteConfig } from "../hooks";
import { errorMessage } from "../api/http";
import { projectQuery } from "../api/queries";
import { toaster } from "../toaster";
import { parseDate } from "../settings/format";
import { Loading, QueryError } from "../components/states";
import { usePageTitle, join_title, project_name } from "../pageTitle";
import { ProjectAdminTabs } from "./ProjectAdminTabs";
import { ProjectMetrics } from "./MetricsTable";
import { RuleEditor } from "./RuleEditor";
import { projectMetricsQuery, projectSettingsQuery, saveGate } from "./api";
import { known_metrics } from "./quality";
import { useUnsavedWarning } from "./useUnsavedWarning";
import {
  check_text, limit_text, rule_rows, new_rule, form_from_gate, gate_from_form, scope_parts, options_texts, expect_batches_text,
  bit_accuracy_choices, bit_accuracy_text,
} from "./rules";
import { Callout, Heading } from "../components/headings";


// Below the fixed navbar, like the Access page
const Page = styled.div`
  box-sizing: border-box;
  width: 100%;
  max-width: 1100px;
  min-width: 0;
  padding: 66px clamp(16px, 4%, 40px) 40px;

  section + section {
    margin-top: 28px;
  }
  h2.${Classes.HEADING} {
    margin-bottom: 8px;
  }
  .qa-muted-line {
    margin: 0 0 12px;
    max-width: 720px;
  }
  .qa-note {
    margin: 12px 0 0;
    max-width: 720px;
    font-size: 12px;
  }
`;

const Checks = styled.ul`
  list-style: none;
  margin: 8px 0 0;
  padding: 0;
  li {
    padding: 2px 0;
  }
`;

// The limits on how many, side by side where there's room
const Counts = styled.div`
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(230px, 1fr));
  gap: 0 24px;
  max-width: 900px;
  margin: 20px 0 0;
  .${Classes.INPUT_GROUP} {
    max-width: 120px;
  }
`;

const showSuccess = message => toaster.show({ message, intent: Intent.SUCCESS, icon: 'tick', timeout: 3000 });


// "only `qa batch perf`, only the label nightly"
const Scope = ({ rule }) => {
  const parts = scope_parts(rule);
  if (parts.length === 0) return <span className={Classes.TEXT_MUTED}>every run</span>;
  return parts.map((part, index) => <span key={part.what}>
    {index > 0 && ', '}{part.text}
    {part.names.map((name, i) => <span key={name}>{i > 0 && (part.what === 'batch' ? ' or ' : ', ')}<code>{name}</code></span>)}
  </span>);
};

// Rules, one per limit, see rule_rows. Limits have a `unit` ("%": they're fractions), or are as qaboard.yaml writes them
// ("5%"). Which runs they check only when a rule doesn't check them all, and their options when one has some.
export const RulesTable = ({ rules, label }) => {
  const { project } = useSelected();
  const { data } = useQuery(projectQuery(project));
  const available_metrics = data?.data?.qatools_metrics?.available_metrics;
  const scoped = rules.some(rule => scope_parts(rule).length > 0);
  const with_options = rules.some(rule => options_texts(rule).length > 0);
  return <div style={{ overflowX: 'auto' }}>
    <HTMLTable compact aria-label={label}>
      <thead>
        <tr><th>Metric</th><th>Check</th><th>Limit</th>{scoped && <th>Runs</th>}{with_options && <th>Options</th>}</tr>
      </thead>
      <tbody>
        {rules.map((rule, index) => <tr key={index}>
          <td><code style={{ overflowWrap: 'anywhere' }}>{rule.metric}</code></td>
          <td>{check_text(rule.kind, rule.aggregate)}</td>
          <td style={{ whiteSpace: 'nowrap' }}>{limit_text(rule.kind, rule.limit, rule.unit, available_metrics?.[rule.metric])}</td>
          {scoped && <td><Scope rule={rule}/></td>}
          {with_options && <td>{options_texts(rule).join(', ')}</td>}
        </tr>)}
      </tbody>
    </HTMLTable>
  </div>;
};

// What the gate checks besides metrics. `none`: what no limit on failed runs means
const OtherChecks = ({ max_failed_runs, max_missed_runs, max_missing_tests, require_bit_accuracy, expect_batches, none, children }) => {
  const expected = expect_batches_text(expect_batches);
  return <Checks>
    <li>Failed runs allowed: <strong>{max_failed_runs ?? none}</strong></li>
    {(max_missed_runs ?? null) !== null && <li>Runs that may miss their targets: <strong>{max_missed_runs}</strong></li>}
    {(max_missing_tests ?? null) !== null && <li>Tests of the reference that may be missing: <strong>{max_missing_tests}</strong></li>}
    {require_bit_accuracy && <li>{bit_accuracy_text(require_bit_accuracy)}</li>}
    {expected && <li>Waits for runs from: <strong>{expected}</strong></li>}
    {children}
  </Checks>;
};


// The gate: section of the reference branch's qaboard.yaml, as `qa gate` reads it. Read-only: it belongs to the commits.
export const YamlRules = ({ reference }) => {
  const { rules } = reference;
  // the server only has the configuration of projects that sent results
  if (!reference.has_config)
    return <section aria-label="Rules in qaboard.yaml">
      <Heading look={4}>Rules in qaboard.yaml</Heading>
      <p className={Classes.TEXT_MUTED} style={{ margin: 0 }}>QA-Board hasn't received results from this project yet.</p>
    </section>;
  let content;
  if (reference.error)
    content = <Callout intent={Intent.WARNING} compact style={{ maxWidth: 720 }}>
      <code>qa gate</code> would stop with: {reference.error}
    </Callout>;
  else if (!reference.has_gate && rules.length === 0)
    content = <p style={{ margin: 0 }}>
      This project's qaboard.yaml has no gate section: <code>qa gate</code> only checks that no run failed.
    </p>;
  else
    content = <>
      {rules.length > 0
        ? <RulesTable rules={rules} label="Rules in qaboard.yaml"/>
        : <p className={Classes.TEXT_MUTED} style={{ margin: 0 }}>No rules on metrics.</p>}
      <OtherChecks max_failed_runs={reference.max_failed_runs} max_missed_runs={reference.max_missed_runs} max_missing_tests={reference.max_missing_tests} require_bit_accuracy={reference.require_bit_accuracy} expect_batches={reference.expect_batches} none="not checked"/>
    </>;
  return <section aria-label="Rules in qaboard.yaml">
    <Heading look={4}>Rules in qaboard.yaml</Heading>
    {content}
    <p className={`${Classes.TEXT_MUTED} qa-note`}>
      From the reference branch{reference.branch && <> (<code>{reference.branch}</code>)</>}. Commits are checked against the rules in their own qaboard.yaml: change them there.
    </p>
  </section>;
};


const looser_rules_choices = [
  { value: 'warn', label: "Say so in the gate's output and comment" },
  { value: 'fail', label: "Fail the gate" },
];

// For those who can't change them
export const ProjectRulesSummary = ({ gate }) => {
  const rules = rule_rows(gate?.rules);
  if (!gate) return <p className={Classes.TEXT_MUTED} style={{ margin: 0 }}>No project rules.</p>;
  const on_looser_rules = looser_rules_choices.find(choice => choice.value === gate.on_looser_rules) ?? looser_rules_choices[0];
  return <>
    {rules.length > 0
      ? <RulesTable rules={rules} label="Project rules"/>
      : <p className={Classes.TEXT_MUTED} style={{ margin: 0 }}>No project rules.</p>}
    <OtherChecks max_failed_runs={gate.max_failed_runs} max_missed_runs={gate.max_missed_runs} max_missing_tests={gate.max_missing_tests} require_bit_accuracy={gate.require_bit_accuracy} expect_batches={gate.expect_batches} none="no project limit">
      <li>When a commit loosens its own rules: <strong>{on_looser_rules.label.toLowerCase()}</strong></li>
    </OtherChecks>
  </>;
};


const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);
// Opening a rule's options isn't a change
const typed_in = form => ({ ...form, rules: form.rules.map(({ options_open: _open, ...rule }) => rule) });

// Owners edit the project rules. Limits are kept as typed: the server validates them like `qa gate` reads them,
// and says what to fix.
// asked: { metric }, a rule to start, from the table of metrics. A new object each time.
export const GateEditor = ({ project, gate, metrics, asked }) => {
  const queryClient = useQueryClient();
  const [form, setForm] = useState(() => form_from_gate(gate));
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState(null);
  // the table of metrics above asks for them too: the metrics to suggest, and what we can tell of the rules
  const { data: recap } = useQuery(projectMetricsQuery(project));
  const known = recap ? known_metrics({ recap, metrics }) : null;
  const saved = form_from_gate(gate);
  // When the rules change on the server (another owner saved them, and the page refreshed), a form nobody touched
  // follows them. What owners are editing stays.
  const [base, setBase] = useState(gate);
  if (!same(base, gate)) {
    setBase(gate);
    if (same(typed_in(form), form_from_gate(base))) setForm(saved);
  }
  const [answered, setAnswered] = useState(asked);
  if (asked && asked !== answered) {
    setAnswered(asked);
    setForm({ ...form, rules: [...form.rules, { ...new_rule(), metric: asked.metric }] });
  }
  // Where to type next: the limit of a rule asked for a metric, the metric of a rule added here
  const formRef = useRef(null);
  const focusLast = selector => { const fields = formRef.current?.querySelectorAll(selector) ?? []; fields[fields.length - 1]?.focus(); };
  useEffect(() => {
    if (asked) focusLast('.qa-rule-limit input');
  }, [asked]);
  const added = useRef(false);
  useEffect(() => {
    if (added.current) focusLast('input[role="combobox"]');
    added.current = false;
  }, [form.rules.length]);
  const bit_accuracies = bit_accuracy_choices(saved.require_bit_accuracy);
  const to_save = gate_from_form(form);
  // rows left empty aren't a change
  const changed = !same(to_save, gate_from_form(saved));

  useUnsavedWarning(changed);

  const update = changes => setForm(form => ({ ...form, ...changes }));
  const updateRule = (index, changes) => setForm(form => ({ ...form, rules: form.rules.map((rule, i) => i === index ? { ...rule, ...changes } : rule) }));
  const addButton = useRef(null);
  const removeRule = index => {
    setForm(form => ({ ...form, rules: form.rules.filter((_, i) => i !== index) }));
    // the next rule takes its place, and the focus. After the last one, there's none
    if (index === form.rules.length - 1) addButton.current?.focus();
  };

  const submit = event => {
    event.preventDefault();
    if (!changed || saving) return;
    setSaving(true);
    setError(null);
    saveGate(queryClient, project, to_save)
      .then(settings => {
        setForm(form_from_gate(settings.gate));
        showSuccess("Saved the project's gate rules");
      })
      // e.g. "gate.rules[0].max_regression: expected a percentage like 5%..."
      .catch(error => setError(errorMessage(error)))
      .finally(() => setSaving(false));
  };
  const reset = () => {
    setForm(saved);
    setError(null);
  };

  const count = (field, label, help) => <FormGroup label={label} labelFor={`gate-${field}`} helperText={help} style={{ margin: '0 0 12px' }}>
    <InputGroup id={`gate-${field}`} type="number" min={0} step={1} placeholder="no limit" value={form[field]} onChange={e => update({ [field]: e.target.value })}/>
  </FormGroup>;

  return <form ref={formRef} onSubmit={submit} aria-label="Project rules">
    {form.rules.map((rule, index) => <RuleEditor
      key={index} name={`Rule ${index + 1}`} row={rule} known={known}
      onChange={changes => updateRule(index, changes)} onRemove={() => removeRule(index)}
    />)}
    {form.rules.length === 0 && <p style={{ margin: '0 0 8px', maxWidth: 720 }}>
      No project rules yet. Start with what must never happen: your main metric getting worse than in the reference, or one test
      under a value nobody would ship.
    </p>}
    <Button ref={addButton} icon="plus" text="Add a rule" style={{ marginTop: 8 }} onClick={() => { added.current = true; update({ rules: [...form.rules, new_rule()] }); }}/>

    <Counts>
      {count('max_failed_runs', 'Failed runs allowed', "They crashed, or their output is unusable. Without a limit here, the commit's own applies.")}
      {count('max_missed_runs', 'Runs that may miss their targets', "They worked, and their result isn't good enough.")}
      {count('max_missing_tests', 'Tests of the reference that may be missing', "The reference ran them, the commit didn't. 0: no commit can pass by dropping the hard tests.")}
    </Counts>
    <FormGroup
      label="Wait for runs from"
      labelFor="gate-expect-batches"
      helperText={<>The batches (<code>qa batch …</code>) that must have runs before the gate decides, comma-separated. Per label: <code>default: ci, perf; nightly: all</code>.</>}
      style={{ margin: '4px 0 12px', maxWidth: 560 }}
    >
      <InputGroup
        id="gate-expect-batches"
        placeholder="e.g. ci, perf"
        value={form.expect_batches}
        onChange={e => update({ expect_batches: e.target.value })}
      />
    </FormGroup>
    <RadioGroup
      label="Output files, compared with the reference's (bit accuracy)"
      name="gate-bit-accuracy"
      style={{ marginTop: 16 }}
      selectedValue={JSON.stringify(form.require_bit_accuracy)}
      onChange={e => update({ require_bit_accuracy: bit_accuracies.find(({ id }) => id === e.currentTarget.value).value })}
    >
      {bit_accuracies.map(({ id, label }) => <Radio key={id} value={id} label={label}/>)}
    </RadioGroup>
    <RadioGroup
      label="When a commit loosens its own rules"
      name="gate-on-looser-rules"
      style={{ marginTop: 16 }}
      selectedValue={form.on_looser_rules}
      onChange={e => update({ on_looser_rules: e.currentTarget.value })}
    >
      {looser_rules_choices.map(choice => <Radio key={choice.value} value={choice.value} label={choice.label}/>)}
    </RadioGroup>
    <p className={Classes.TEXT_MUTED} style={{ margin: '0 0 16px', fontSize: 12 }}>Compared with the rules of the reference's qaboard.yaml.</p>

    {error && <Callout intent={Intent.DANGER} role="alert" compact style={{ marginBottom: 12, maxWidth: 720 }}>{error}</Callout>}
    <div style={{ display: 'flex', gap: 8 }}>
      <Button type="submit" intent={Intent.PRIMARY} text="Save" loading={saving} disabled={!changed}/>
      <Button text="Reset" disabled={saving || same(typed_in(form), saved)} onClick={reset}/>
    </div>
  </form>;
};


// "Last changed by alice on Nov 10, 2026, 11:00 AM"
const LastChanged = ({ gate_updated }) => {
  const date = parseDate(gate_updated?.at);
  if (!gate_updated || (!gate_updated.by && !date?.isValid)) return null;
  return <p className={`${Classes.TEXT_MUTED} qa-note`}>
    Last changed{gate_updated.by && <> by {gate_updated.by}</>}
    {date?.isValid && <> on <time dateTime={gate_updated.at}>{formatDateTime(date, DateTime.DATETIME_MED)}</time></>}
  </p>;
};

// `settings`: what the server answers, see projectSettingsQuery
export const ProjectRules = ({ settings, asked }) => <section aria-label="Project rules">
  <Heading look={4}>Project rules</Heading>
  <p className={`${Classes.TEXT_MUTED} qa-muted-line`}>
    Checked on every commit, on top of the commit's own rules. No commit can change them.
  </p>
  {settings.can_manage
    // another project: its own rules
    ? <GateEditor key={settings.project} project={settings.project} gate={settings.gate} metrics={settings.metrics} asked={asked}/>
    : <ProjectRulesSummary gate={settings.gate}/>}
  <LastChanged gate_updated={settings.gate_updated}/>
  <p className={`${Classes.TEXT_MUTED} qa-note`}>
    Project rules need a recent qa in your CI: the oldest versions ignore them, others stop and ask for an upgrade when a rule uses what
    they don't know.
  </p>
</section>;


const ProjectGate = ({ project }) => {
  const { data, isPending, error, refetch } = useQuery(projectSettingsQuery(project));
  const [asked, setAsked] = useState(null);
  if (isPending) return <Loading label="Loading the gate's rules"/>;
  // projects users can't see are handled around the page (ProjectAccessGate). Once loaded, the page stays: a
  // failed refresh doesn't throw away what owners are editing.
  if (!data) return <QueryError error={error} refetch={refetch} what="the gate's rules"/>;
  return <>
    <ProjectMetrics settings={data} onAddRule={metric => setAsked({ metric })}/>
    <YamlRules reference={data.reference}/>
    <ProjectRules settings={data} asked={asked}/>
  </>;
};


export const GatePage = () => {
  const { project } = useSelected();
  const { docs_root } = useSiteConfig();
  usePageTitle(join_title('Quality', project_name(project)));
  return <Page>
    <ProjectAdminTabs project={project} current="gate"/>
    <Heading look={2} level={1} style={{ marginBottom: 4 }}>Quality</Heading>
    <p style={{ margin: '0 0 20px', maxWidth: 720, overflowWrap: 'anywhere' }}>
      What <strong>{project}</strong> measures, and what its quality gate requires: in your CI, <code>qa gate</code> fails
      a commit whose results regress against the reference.{' '}
      <a href={`${docs_root}docs/quality-gate`} target="_blank" rel="noopener noreferrer">Quality gate docs</a>
    </p>
    <ProjectGate project={project}/>
  </Page>;
};

export default GatePage;
