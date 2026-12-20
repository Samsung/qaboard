// Admin → Users → a user → Limits: their new runs this month, and what admins set for them instead of the server's
// limits (backend/limits.py PERSON_LIMITS): the server's setting, no limit, or another number
import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Button, Classes, HTMLSelect, HTMLTable, InputGroup, Intent } from "@blueprintjs/core";

import { errorMessage } from "../api/http";
import { toaster } from "../toaster";
import { userLimitsQuery, setUserLimits } from "./api";
import { RunsMeter } from "../quotas/RunsThisMonth";
import { Heading } from "../components/headings";


const names = {
  runs_per_person_month: { label: 'New runs per month', unit: 'runs', setting: 'limits.runs_per_person_month' },
  requests_per_minute: { label: 'API requests per minute', unit: 'requests', setting: 'limits.requests_per_minute' },
};

// what the form shows for a limit: "default" (the server's setting), "none" (no limit) or "number"
const modeOf = limit => !limit?.override ? 'default' : limit.value === null || limit.value === undefined ? 'none' : 'number';

// The form's rows as the server takes them: {name: number | null}, without those that take the server's setting.
// null when a number isn't one
export const overridesOf = rows => {
  const limits = {};
  for (const [name, { mode, value }] of Object.entries(rows)) {
    if (mode === 'none') limits[name] = null;
    if (mode === 'number') {
      const number = Number(String(value).trim());
      if (!Number.isInteger(number) || number < 1) return null;
      limits[name] = number;
    }
  }
  return limits;
};

const exemptions = {
  admin: "Admins aren't limited.",
  service_account: "The instance's service accounts aren't limited, unless you set them a limit here.",
};

const LimitsForm = ({ id, user_name, limits }) => {
  const queryClient = useQueryClient();
  const initial = Object.fromEntries(Object.keys(names).map(name => [name, { mode: modeOf(limits[name]), value: limits[name]?.value ?? '' }]));
  const [rows, setRows] = useState(initial);
  const [busy, setBusy] = useState(false);
  const overrides = overridesOf(rows);
  const changed = JSON.stringify(rows) !== JSON.stringify(initial);
  const save = () => {
    setBusy(true);
    setUserLimits(queryClient, id, overrides)
      .then(() => toaster.show({ message: `Saved the limits of ${user_name}`, intent: Intent.SUCCESS, icon: 'tick', timeout: 3000 }))
      .catch(error => toaster.show({ message: errorMessage(error), intent: Intent.DANGER, timeout: 8000 }))
      .finally(() => setBusy(false));
  };
  const serverText = limit => limit?.default ? `The server's: ${limit.default.toLocaleString('en')}` : "The server's: no limit";
  return <>
    <HTMLTable compact aria-label="Their limits">
      <tbody>
        {Object.entries(names).map(([name, { label, unit, setting }]) => <tr key={name}>
          <th scope="row" style={{ verticalAlign: 'middle' }}>{label}</th>
          <td>
            <HTMLSelect aria-label={label} value={rows[name].mode} title={setting}
              onChange={e => setRows({ ...rows, [name]: { ...rows[name], mode: e.target.value } })}
              options={[{ value: 'default', label: serverText(limits[name]) }, { value: 'none', label: 'No limit' }, { value: 'number', label: 'Another number' }]}/>
          </td>
          <td>
            {rows[name].mode === 'number' && <InputGroup aria-label={`${label}: number`} inputMode="numeric" style={{ width: 120 }} placeholder={unit}
              value={String(rows[name].value)} onChange={e => setRows({ ...rows, [name]: { ...rows[name], value: e.target.value } })}
              intent={overridesOf({ [name]: rows[name] }) === null ? Intent.DANGER : Intent.NONE}/>}
          </td>
        </tr>)}
      </tbody>
    </HTMLTable>
    <Button style={{ marginTop: 8 }} intent={Intent.PRIMARY} text="Save the limits" disabled={!changed || overrides === null} loading={busy} onClick={save}/>
  </>;
};

export const UserLimits = ({ id, user_name }) => {
  const { data } = useQuery(userLimitsQuery(id));
  // servers from before these limits, or a request that failed: nothing to show
  if (!data?.limits || !data?.runs) return null;
  const { runs } = data;
  return <section aria-label="Limits" style={{ marginBottom: 24 }}>
    <Heading look={4}>Limits</Heading>
    <p className={Classes.TEXT_MUTED} style={{ maxWidth: 720 }}>
      Instead of the server's limits (Settings → Projects and access), for {user_name} only. Their runs are counted by the account that sends them, all projects together.
    </p>
    {runs.exempt
      ? <p>{exemptions[runs.exempt]}</p>
      : runs.counted_for
        ? <p>Its runs count for <strong>{runs.counted_for}</strong>, who created it, unless you set it a limit of its own.</p>
        : <RunsMeter runs={runs} label="Their new runs this month" style={{ maxWidth: 420, marginBottom: 12 }}/>}
    {/* a new form when what's saved changes */}
    <LimitsForm key={JSON.stringify(data.limits)} id={id} user_name={user_name} limits={data.limits}/>
  </section>;
};

export default UserLimits;
