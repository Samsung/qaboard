// How long a project's results and artifacts are kept, in words and in the form of its Retention page
// (RetentionPage.jsx). The server decides what applies: backend/backend/retention.py.

export const FOREVER = 'forever';
// artifacts: deleted with the commit's results
export const WITH_RESULTS = 'results';

const units = { y: 'year', m: 'month', w: 'week', d: 'day', h: 'hour', min: 'minute', s: 'second' };
const days_of = { y: 365, m: 31, w: 7, d: 1, h: 1 / 24, min: 1 / 1440, s: 1 / 86400 };
const parts_of = value => [...`${value ?? ''}`.matchAll(/(\d+(?:\.\d+)?)\s*(y|min|m|w|d|h|s)[a-z]*/g)].map(([, count, unit]) => ({ count: Number(count), unit }));

// "2weeks 3d" => "2 weeks 3 days"
export const duration_text = value => parts_of(value).map(({ count, unit }) => `${count} ${units[unit]}${count === 1 ? '' : 's'}`).join(' ') || `${value ?? ''}`;

// In days, like the server counts them (backend/durations.py)
export const days = value => value === FOREVER ? Infinity : parts_of(value).reduce((sum, { count, unit }) => sum + count * days_of[unit], 0);

// "Deleted 1 month after the commit's last run"
export const kept_text = value => value === FOREVER ? 'Kept forever' : `Deleted ${duration_text(value)} after the commit's last run`;

const presets = ['2weeks', '1month', '3months', '6months', '1year', '2years', FOREVER];

// The durations to pick from: those the server allows, and the one saved
export const duration_options = ({ max = FOREVER, saved } = {}) => {
  const values = presets.filter(value => days(value) <= days(max));
  for (const value of [max, saved])
    if (value && value !== WITH_RESULTS && !values.some(other => days(other) === days(value))) values.push(value);
  return values.sort((a, b) => days(a) - days(b)).map(value => ({ value, label: value === FOREVER ? 'Forever' : duration_text(value) }));
};

// What owners edit. `inherit`: nothing is set here
export const form_from = own => ({
  inherit: !own,
  results: own?.results ?? '',
  artifacts: own?.artifacts ?? FOREVER,
  keep_artifacts: (own?.keep_artifacts ?? []).join(', '),
  reference_branch: !!own?.reference_branch,
});

// The form => what to save: null to inherit
export const retention_from = form => form.inherit ? null : {
  results: form.results || null,
  artifacts: form.artifacts,
  keep_artifacts: form.keep_artifacts.split(/[\n,]/).map(name => name.trim()).filter(Boolean),
  reference_branch: form.reference_branch,
};
