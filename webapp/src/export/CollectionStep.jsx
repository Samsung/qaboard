// The Export dialog's "Save as a collection": the exported files become inputs of the project, with where they come
// from, listed by a new collection (docs/design/export-to-collection.md, backend/export_collections.py)
import { useId } from "react";
import { Classes, FormGroup, InputGroup, Intent, SegmentedControl, Switch, TextArea } from "@blueprintjs/core";

import { Heading } from "../components/headings";
import { name_problem } from "../inputs/api";

// like the collections' save dialog: personal first, or shared with the project
const visibility_options = [
  { label: 'Only me', value: 'personal', icon: 'person' },
  { label: 'Everyone on the project', value: 'shared', icon: 'people' },
];

// `value`: {enabled, name, description, notes (null: the provenance), visibility}. `name_check`: what the server says
// of the name (GET /collections/name-check: {name, available, error})
export const CollectionStep = ({ project, value, onChange, provenance, can_share, can_create, name_check }) => {
  const id = useId();
  const problem = value.name ? name_problem(value.name) : null;
  // the server's word on the name, when ours has nothing to say
  const name_error = problem ?? (name_check?.available === false ? name_check.error : null);
  // the files become inputs of the project, like `qa inputs add`: its developers only (collections.write, GET
  // /collections' can_share), personal collection or not
  const allowed = can_create !== false && can_share !== false;
  const why_not = can_create === false ? 'Sign in to save collections.'
    : `Saving exported files as a collection adds them to ${project}'s inputs: only its developers can.`;
  return <section aria-label="Save as a collection" style={{ marginBottom: 18 }}>
    <Heading look={4} level={3}>Collection <span className={Classes.TEXT_MUTED} style={{ fontWeight: 400, fontSize: 13 }}>(optional)</span></Heading>
    <Switch role="switch" aria-checked={value.enabled && allowed} checked={value.enabled && allowed} disabled={!allowed} onChange={e => onChange({ enabled: e.target.checked })} style={{ marginBottom: value.enabled && allowed ? 8 : 0 }}
      label="Save the exported files as a collection"/>
    {!(value.enabled && allowed) && <p className={Classes.TEXT_MUTED} style={{ fontSize: 12, margin: '2px 0 0 38px' }}>
      {allowed ? "For later batches and scripts, e.g. a simulator's outputs as training data: each file becomes an input that says which run made it." : why_not}
    </p>}
    {value.enabled && allowed && <div style={{ paddingLeft: 26 }}>
      <p className={Classes.TEXT_MUTED} style={{ fontSize: 12, margin: '0 0 8px' }}>
        The files are <strong>copied</strong>, into files that aren't there yet: links are the runs' own files, and break when the runs are cleaned up.
        Each file becomes an input of {project}, made from its run's input by the run.
      </p>
      <FormGroup label="Collection name" labelFor={`${id}-name`} intent={name_error ? Intent.DANGER : undefined}
        helperText={name_error ?? <>Use “/” for groups, e.g. <code>sim/training</code>.</>}>
        <InputGroup id={`${id}-name`} className={Classes.MONOSPACE_TEXT} value={value.name} placeholder="sim/training" maxLength={250}
          intent={name_error ? Intent.DANGER : undefined}
          leftElement={<span className={Classes.TEXT_MUTED} style={{ display: 'inline-flex', alignItems: 'center', height: 30, padding: '0 1px 0 10px', fontFamily: 'var(--qa-font-mono, monospace)', fontSize: 13 }}>{project}:</span>}
          onChange={e => onChange({ name: e.target.value })}/>
      </FormGroup>
      <FormGroup label="Description" labelFor={`${id}-description`} labelInfo="(optional)">
        <TextArea id={`${id}-description`} fill rows={2} value={value.description} maxLength={20000} onChange={e => onChange({ description: e.target.value })}/>
      </FormGroup>
      <FormGroup label="Notes for version 1" labelFor={`${id}-notes`} helperText="Where the files come from: edit it if you like.">
        <TextArea id={`${id}-notes`} fill rows={2} value={value.notes ?? provenance} maxLength={20000} onChange={e => onChange({ notes: e.target.value })}/>
      </FormGroup>
      <FormGroup label="Who sees it" style={{ marginBottom: 0 }} helperText={value.visibility === 'shared'
        ? 'Everyone on the project, in lists and in their batches.'
        : 'Only you, in your lists and your batches. Share it later from its page.'}>
        <SegmentedControl aria-label="Who sees it" size="small" value={value.visibility} options={visibility_options} onValueChange={visibility => onChange({ visibility })}/>
      </FormGroup>
    </div>}
  </section>;
};

export default CollectionStep;
