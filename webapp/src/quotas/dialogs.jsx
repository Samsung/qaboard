// Setting a limit, and asking for more
import { useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { Button, Classes, Dialog, DialogBody, DialogFooter, FormGroup, InputGroup, Intent, Radio, RadioGroup, TextArea } from "@blueprintjs/core";

import { errorMessage } from "../api/http";
import { toaster } from "../toaster";
import { formatBytes } from "../storage/format";
import { askForMore, setQuota } from "./api";
import { SizeInput, toBytes, toSize, units } from "./Meter";
import { Callout } from "../components/headings";


export const showSuccess = message => toaster.show({ message, intent: Intent.SUCCESS, icon: 'tick', timeout: 3000 });
export const showError = error => toaster.show({ message: errorMessage(error), intent: Intent.DANGER, icon: 'error', timeout: 8000 });

// `target`: {subject, scope, user_name, place}; `current`: {limit, own}: the limit now, and whether it is the
// subject's own (it can go back to the default) or a default; `fallback`: what applies without it, in words
export const LimitDialog = ({ title, about, target, current, fallback = 'no limit', used, onClose }) => {
  const queryClient = useQueryClient();
  const limited = current?.limit !== null && current?.limit !== undefined;
  const [kind, setKind] = useState(current && !limited ? 'none' : 'limit');
  const [size, setSize] = useState(() => toSize(limited ? current.limit : null));
  const [note, setNote] = useState(current?.own ? current.note ?? '' : '');
  const [busy, setBusy] = useState(null);
  const [error, setError] = useState(null);
  const bytes = toBytes(size);
  const send = (change, done, which) => {
    setBusy(which);
    setError(null);
    setQuota(queryClient, target, change)
      .then(() => { showSuccess(done); onClose(); })
      .catch(e => setError(errorMessage(e)))
      .finally(() => setBusy(null));
  };
  const save = event => {
    event.preventDefault();
    if (kind === 'limit' && bytes === null) return;
    send({ limit: kind === 'none' ? null : bytes, note }, kind === 'none' ? `No limit for ${about}` : `${about}: ${formatBytes(bytes)}`, 'save');
  };
  return <Dialog isOpen onClose={onClose} title={title} icon="dashboard" style={{ width: 'min(520px, calc(100vw - 32px))' }}>
    <form onSubmit={save} aria-label={title} noValidate>
      <DialogBody>
        <p style={{ overflowWrap: 'anywhere' }}>How much <strong>{about}</strong> can store.{used !== undefined && used !== null && <> Now: {formatBytes(used)}.</>}</p>
        <RadioGroup selectedValue={kind} onChange={e => setKind(e.currentTarget.value)}>
          <Radio value="limit" label="At most"/>
          <div style={{ margin: '0 0 12px 26px' }}>
            <SizeInput size={size} onChange={value => { setSize(value); setKind('limit'); }} label="Limit" autoFocus={kind === 'limit'}/>
            {kind === 'limit' && bytes !== null && used > bytes && <div className={Classes.TEXT_MUTED} style={{ marginTop: 6, fontSize: 12 }}>
              Less than what is stored: new files are refused until {formatBytes(used - bytes)} are deleted. Nothing is deleted for you.
            </div>}
          </div>
          <Radio value="none" label={`No limit${fallback !== 'no limit' ? ', whatever the default says' : ''}`}/>
        </RadioGroup>
        <FormGroup label="Note" labelInfo="(optional)" labelFor="quota-note" style={{ marginTop: 12, marginBottom: 0 }}>
          <InputGroup id="quota-note" value={note} onChange={e => setNote(e.target.value)} placeholder="Why, until when…" maxLength={500}/>
        </FormGroup>
        {error && <Callout intent={Intent.DANGER} role="alert" compact style={{ marginTop: 12 }}>{error}</Callout>}
      </DialogBody>
      <DialogFooter actions={<>
        <Button text="Cancel" onClick={onClose} disabled={!!busy}/>
        <Button type="submit" intent={Intent.PRIMARY} text="Save" loading={busy === 'save'} disabled={!!busy || (kind === 'limit' && bytes === null)}/>
      </>}>
        {current?.own && <Button variant="minimal" icon="reset" text={`Back to the default (${fallback})`} loading={busy === 'remove'} disabled={!!busy}
          onClick={() => send({ remove: true }, `${about}: back to the default`, 'remove')}/>}
      </DialogFooter>
    </form>
  </Dialog>;
};

// `target`: {subject: member | user | project, scope, place}; `meter`: what limits it now
export const AskDialog = ({ target, about, meter, decides, onClose }) => {
  const queryClient = useQueryClient();
  // twice the limit, in round numbers
  const [size, setSize] = useState(() => toSize(Math.max(2 * meter.limit, units.GB)));
  const [message, setMessage] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const bytes = toBytes(size);
  const enough = bytes !== null && bytes > meter.limit;
  const submit = event => {
    event.preventDefault();
    if (!enough) return;
    setBusy(true);
    setError(null);
    askForMore(queryClient, target, { limit: bytes, message })
      .then(() => { showSuccess(`Asked ${decides} for ${formatBytes(bytes)}`); onClose(); })
      .catch(e => setError(errorMessage(e)))
      .finally(() => setBusy(false));
  };
  return <Dialog isOpen onClose={onClose} title="Ask for more storage" icon="envelope" style={{ width: 'min(520px, calc(100vw - 32px))' }}>
    <form onSubmit={submit} aria-label="Ask for more storage" noValidate>
      <DialogBody>
        <p style={{ overflowWrap: 'anywhere' }}>
          <strong>{about}</strong> can store {formatBytes(meter.limit)}, and uses {formatBytes(meter.used)}. {decides[0].toUpperCase() + decides.slice(1)} decide,
          and get an email if this server sends emails.
        </p>
        <FormGroup label="New limit" labelFor="quota-wanted" helperText={bytes !== null && !enough ? `Ask for more than ${formatBytes(meter.limit)}.` : undefined} intent={bytes !== null && !enough ? Intent.DANGER : Intent.NONE}>
          <SizeInput id="quota-wanted" size={size} onChange={setSize} label="New limit" autoFocus/>
        </FormGroup>
        <FormGroup label="Why" labelInfo="(helps them decide)" labelFor="quota-why" style={{ marginBottom: 0 }}>
          <TextArea id="quota-why" fill value={message} onChange={e => setMessage(e.target.value)} placeholder="What you need it for, for how long, what you already deleted…" maxLength={2000} rows={3}/>
        </FormGroup>
        {error && <Callout intent={Intent.DANGER} role="alert" compact style={{ marginTop: 12 }}>{error}</Callout>}
      </DialogBody>
      <DialogFooter actions={<>
        <Button text="Cancel" onClick={onClose} disabled={busy}/>
        <Button type="submit" intent={Intent.PRIMARY} icon="envelope" text="Ask" loading={busy} disabled={busy || !enough}/>
      </>}/>
    </form>
  </Dialog>;
};
