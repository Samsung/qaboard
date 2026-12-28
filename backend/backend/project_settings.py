"""
What a project's owners set from its Admin pages (docs/rfcs/project-admin.md), kept in models/ProjectSettings.

The quality gate's settings are stored as written, in qaboard.yaml's format, and validated with the CLI's parser:
one vocabulary, one validation. `qa gate` gets them with the numbers it compares (api/compare.py), and checks the
project's rules on top of the commit's own: a commit can't change them.

The metrics' settings (the Quality page's table, docs/rfcs/metrics.md) say which metrics come first on every page, and
which way is better and how much change is tolerated where the owners decide it rather than the code: {"key": ["psnr",
"runtime"], "definitions": {"psnr": {"smaller_is_better": false, "tolerance": "1%"}}, "count_failed_runs": true}. They win over what commits declare: qaboard/key_metrics.py applies them.
"""
import json
from typing import Any, Dict, Optional, Tuple

from qaboard.gate_config import parse_config, GateConfigError, Rule, ON_LOOSER_RULES, PROJECT_GATE_KEYS as GATE_KEYS
from qaboard.key_metrics import OWNERS_FIELDS
from qaboard.tolerance import clean_tolerance

# GATE_KEYS: what a project's gate settings can have, as `qa gate` reads them. `expect_batches`: the batches that
# must have runs, on top of those the commit's qaboard.yaml expects. ON_LOOSER_RULES: when a commit's own rules
# are looser than the reference's, say so (warn), or fail the gate.
MAX_RULES = 200
# `qa gate` gets them with each comparison, the page with the project's settings: they stay small
MAX_GATE_BYTES = 64 * 1024
# "Key" metrics are the few people look at first. The server aggregates 20 at once in lists (max_aggregated_metrics)
MAX_KEY_METRICS = 20
MAX_METRIC_DEFINITIONS = 500
# count_failed_runs: comparisons and the gate's rules on all the runs leave failed runs out, unless it's true (compare.py)
METRICS_KEYS = ('key', 'definitions', 'count_failed_runs')


class SettingsError(ValueError):
  pass


def clean_gate(gate: Any) -> Optional[Dict[str, Any]]:
  """
  The gate settings to save, from what the web app sent. None removes them. Raises SettingsError with what to fix.
  """
  if gate is None:
    return None
  if not isinstance(gate, dict):
    raise SettingsError("gate: expected an object with " + ', '.join(f'`{key}`' for key in GATE_KEYS))
  unknown = set(gate) - set(GATE_KEYS)
  if unknown:
    raise SettingsError(f"gate: unknown keys {', '.join(sorted(unknown))}. Use: {', '.join(GATE_KEYS)}")
  rules = gate.get('rules') or []
  if isinstance(rules, list) and len(rules) > MAX_RULES:
    raise SettingsError(f"gate.rules: at most {MAX_RULES} rules")
  on_looser_rules = gate.get('on_looser_rules') or 'warn'
  if on_looser_rules not in ON_LOOSER_RULES:
    raise SettingsError(f"gate.on_looser_rules: expected one of {', '.join(ON_LOOSER_RULES)}, got {on_looser_rules!r}")
  cleaned = {
    'rules': rules,
    # unlike in qaboard.yaml, no value means no limit from the project: the commit's own applies
    'max_failed_runs': gate.get('max_failed_runs'),
    'require_bit_accuracy': gate.get('require_bit_accuracy') or False,
  }
  # Only when set: settings saved before it existed, and older `qa`, don't have it. A list, or a list per label.
  expect_batches = gate.get('expect_batches')
  if expect_batches not in (None, [], {}):
    cleaned['expect_batches'] = expect_batches
  # ...and the same for these limits: a `qa` that doesn't know a setting stops, rather than half-apply the project's
  for limit in ('max_missed_runs', 'max_missing_tests'):
    if gate.get(limit) is not None:
      cleaned[limit] = gate[limit]
  # who may accept what breaks the project's rules, from the pull request. Not set: nobody
  if gate.get('accept') is not None:
    cleaned['accept'] = gate['accept']
  try:
    parse_config({'gate': cleaned})
  except GateConfigError as e:
    raise SettingsError(str(e))
  cleaned = {**cleaned, 'on_looser_rules': on_looser_rules}
  if len(json.dumps(cleaned)) > MAX_GATE_BYTES:
    raise SettingsError(f"gate: too long, at most {MAX_GATE_BYTES // 1024} KB: fewer rules, or shorter names and patterns")
  return cleaned


def rule_row(rule: Rule) -> Dict[str, Any]:
  """
  A limit of a rule, and which runs it checks: `batch`, `label`, `input`, `configuration` and `platform` are lists of names or
  patterns, None for all. `metric` can be a pattern: the metrics it stands for are known once there are results.
  `reference`: None for the gate's. `allowed_tests`: 2, or "5%", None for limits that aren't on each test, or that allow none.
  """
  # `unit`: only for limits on changes that give one, like `1 dB` or `5%` (the limit is then a fraction). Without one, the
  # limit is a value like those runs return (qaboard/tolerance.py)
  unit = {'unit': rule.unit} if rule.unit else {}
  return {'metric': rule.metric, 'kind': rule.kind, 'limit': rule.limit, **unit, 'aggregate': rule.aggregate, 'batch': rule.batch, 'label': rule.label, 'input': rule.input,
          'configuration': rule.configuration, 'platform': rule.platform, 'allowed_tests': rule.allowed_tests, 'missing_values': rule.missing_values,
          'reference': rule.reference, 'on_fail': rule.on_fail}


def describe_yaml_gate(config: Optional[Dict[str, Any]]) -> Dict[str, Any]:
  """
  The `gate:` section of a qaboard.yaml, as the Quality gate page shows it: one row per limit, as `qa gate` reads them.
  `has_config`: whether we have a configuration at all (projects that never sent results don't).
  """
  # `batches`: the labels checked, by their older name. `expect_batches`: {label or pattern, '*' for all: [batches]}
  empty = {'rules': [], 'max_failed_runs': None, 'max_missed_runs': None, 'max_missing_tests': None, 'require_bit_accuracy': False, 'accept': None, 'reference': None, 'labels': [], 'batches': [],
           'expect_batches': {}, 'error': None}
  if not isinstance(config, dict):
    return {'has_config': False, 'has_gate': False, **empty}
  gate = config.get('gate')
  described: Dict[str, Any] = {'has_config': True, 'has_gate': isinstance(gate, dict) and bool(gate), **empty}
  try:
    parsed = parse_config({'gate': gate, 'project': config.get('project') if isinstance(config.get('project'), dict) else {}})
  except GateConfigError as e:
    described['error'] = str(e)
    return described
  described.update(
    rules=[rule_row(rule) for rule in parsed.rules],
    max_failed_runs=parsed.max_failed_runs if described['has_gate'] else None,
    max_missed_runs=parsed.max_missed_runs,
    max_missing_tests=parsed.max_missing_tests,
    require_bit_accuracy=parsed.require_bit_accuracy,
    accept=parsed.accept,
    reference=parsed.reference,
    labels=parsed.labels,
    batches=parsed.labels,
    expect_batches=parsed.expect_batches,
  )
  return described


def _metric_name(name: Any, where: str) -> str:
  from .metrics_definitions import FORBIDDEN_KEYS, MAX_KEY_LENGTH
  if not isinstance(name, str) or not name.strip() or len(name) > MAX_KEY_LENGTH or name in FORBIDDEN_KEYS or name.startswith('.'):
    raise SettingsError(f"{where}: expected the name of a metric, got {str(name)[:50]!r}")
  return name


def clean_metrics(metrics: Any) -> Optional[Dict[str, Any]]:
  """The metrics' settings to save. None, or nothing set, removes them. Raises SettingsError with what to fix."""
  if metrics is None:
    return None
  if not isinstance(metrics, dict):
    raise SettingsError("metrics: expected an object with `key` and `definitions`")
  if unknown := set(metrics) - set(METRICS_KEYS):
    raise SettingsError(f"metrics: unknown keys {', '.join(sorted(map(str, unknown)))}. Use: {', '.join(METRICS_KEYS)}")
  key, definitions = metrics.get('key') or [], metrics.get('definitions') or {}
  if not isinstance(key, list):
    raise SettingsError("metrics.key: expected a list of metrics, the most important first")
  key = list(dict.fromkeys(_metric_name(name, 'metrics.key') for name in key))
  if len(key) > MAX_KEY_METRICS:
    raise SettingsError(f"metrics.key: at most {MAX_KEY_METRICS} key metrics")
  if not isinstance(definitions, dict):
    raise SettingsError("metrics.definitions: expected an object, {metric: {smaller_is_better, tolerance}}")
  if len(definitions) > MAX_METRIC_DEFINITIONS:
    raise SettingsError(f"metrics.definitions: at most {MAX_METRIC_DEFINITIONS} metrics")
  count_failed_runs = metrics.get('count_failed_runs')
  if not isinstance(count_failed_runs, (bool, type(None))):
    raise SettingsError("metrics.count_failed_runs: expected true or false")
  cleaned = {}
  for name, definition in definitions.items():
    _metric_name(name, 'metrics.definitions')
    if not isinstance(definition, dict) or not definition or set(definition) - set(OWNERS_FIELDS):
      raise SettingsError(f"metrics.definitions.{name}: expected {{smaller_is_better, tolerance}}")
    cleaned[name] = dict(definition)
    if 'smaller_is_better' in definition and not isinstance(definition['smaller_is_better'], (bool, type(None))):
      raise SettingsError(f"metrics.definitions.{name}.smaller_is_better: expected true, false or null")
    if 'tolerance' in definition:
      cleaned[name]['tolerance'] = clean_tolerance(definition['tolerance'])
      if cleaned[name]['tolerance'] is None:
        raise SettingsError(f"metrics.definitions.{name}.tolerance: expected a percentage of the reference's value, like \"2%\", or a number in the metric's unit, like \"0.1 dB\" or 0.05, got {str(definition['tolerance'])[:50]!r}")
  if not key and not cleaned and not count_failed_runs:
    return None
  # only when set, like in the settings saved before it existed
  return {'key': key, 'definitions': cleaned, **({'count_failed_runs': True} if count_failed_runs else {})}


def get_settings(session, project_id: str):
  from .models import ProjectSettings
  return session.get(ProjectSettings, project_id)


def gate_settings(session, project_id: str) -> Optional[Dict[str, Any]]:
  """The project's gate settings, None if its owners set none"""
  settings = get_settings(session, project_id)
  gate = (settings.data or {}).get('gate') if settings is not None else None
  return gate if isinstance(gate, dict) else None


def metrics_settings(session, project_id: str) -> Optional[Dict[str, Any]]:
  """What the project's owners set about its metrics, {key, definitions, count_failed_runs}, None if nothing"""
  settings = get_settings(session, project_id)
  metrics = (settings.data or {}).get('metrics') if settings is not None else None
  return metrics if isinstance(metrics, dict) else None


def agents_settings(session, project_id: str) -> Optional[Dict[str, Any]]:
  """What the project's owners set about its agents, {wait_minutes}, None if nothing"""
  settings = get_settings(session, project_id)
  agents = (settings.data or {}).get('agents') if settings is not None else None
  return agents if isinstance(agents, dict) else None


def clean_agents(wait_minutes: Any) -> Optional[Dict[str, Any]]:
  """The agents' settings to save. None: the server's `agents.wait_minutes` applies. Raises SettingsError"""
  from .settings import MAX_AGENTS_WAIT_MINUTES
  if wait_minutes is None:
    return None
  if not isinstance(wait_minutes, int) or isinstance(wait_minutes, bool) or not 0 <= wait_minutes <= MAX_AGENTS_WAIT_MINUTES:
    raise SettingsError(f"wait_minutes: expected a whole number of minutes from 0 (batches wait until an agent comes) to {MAX_AGENTS_WAIT_MINUTES}, or null for the server's")
  return {'wait_minutes': wait_minutes}


def save_section(session, project_id: str, section: str, value: Optional[Dict[str, Any]], user=None, now=None) -> Tuple[Optional[Dict[str, Any]], Optional[Dict[str, Any]]]:
  """
  Saves the cleaned settings of a section, "gate", "metrics", "agents", "retention"... (None removes them). Returns (before, after). The caller
  audits and commits.
  """
  from sqlalchemy.orm.attributes import flag_modified
  from .clock import utcnow
  from .models import ProjectSettings
  now = now or utcnow()
  settings = get_settings(session, project_id)
  if settings is None:
    settings = ProjectSettings(project_id=project_id, data={}, updated={})
    session.add(settings)
  before = (settings.data or {}).get(section)
  data, updated = dict(settings.data or {}), dict(settings.updated or {})
  if value is None:
    data.pop(section, None)
  else:
    data[section] = value
  updated[section] = {'at': now.isoformat() + 'Z', 'by': getattr(user, 'user_name', None), 'by_id': getattr(user, 'id', None)}
  settings.data, settings.updated = data, updated
  settings.updated_by_id = getattr(user, 'id', None)
  settings.updated_at = now
  flag_modified(settings, 'data')
  flag_modified(settings, 'updated')
  return before, value


def gate_changes(before: Optional[Dict[str, Any]], after: Optional[Dict[str, Any]], keys=GATE_KEYS) -> Dict[str, Any]:
  """For the audit log: {field: {from, to}} for what changed. `keys`: the section's"""
  before, after = before or {}, after or {}
  return {key: {'from': before.get(key), 'to': after.get(key)} for key in keys if before.get(key) != after.get(key)}
