"""
Tables of results as runs, one per row: `qa upload --each-row results.csv` (qaboard/upload_command.py). For the tables
that benchmarks and sweeps write: hap.py's extended.csv, a CSV of a sweep, a spreadsheet saved as TSV.

    stratum,type,Recall,Latency (ms),caller
    GC>70,SNP,0.691,12.5,v2.1            --input-from stratum,type  ->  the run GC>70/SNP: Recall 0.691, Latency 12.5 ms

What each column gives, in this order:
- those named by --input-from: the run's input, joined with "/"; by --config-from: a configuration, {column: value};
  by --metadata-from: the input's metadata.
- numbers and true/false: a metric. A unit in the header, "Latency (ms)" or "size [MB]", is the metric's suffix, and so
  is the % of values like 93.1%.
- texts: the input's metadata when all the rows of an input have the same, else a parameter of the run: metadata is the
  input's, for all its runs.
Empty cells, NA, NaN, None, null, - and . are missing values: that run doesn't have the metric.

This module only reads: it needs the standard library, and imports nothing that reads the project.
"""
import csv
import io
import math
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from collections.abc import Collection, Mapping, Sequence

from .metrics import Metric

MISSING = frozenset(('', 'na', 'n/a', '#n/a', 'nan', 'none', 'null', '-', '.'))
BOOLEANS = {'true': True, 'false': False}
DELIMITERS = (',', '\t', ';', '|')
# What every run has of its own (active_run.RESERVED_METRICS): these columns set it
OWN_METRICS = ('is_failed', 'compute_time')


class TableError(ValueError):
  """The table can't be read as runs: said to the user, with the options of `qa upload`"""


@dataclass
class Table:
  path: Path
  columns: list[str]
  # what the file has, by column, and the line each row starts at
  rows: list[dict[str, str]]
  lines: list[int]


@dataclass
class RowRun:
  """A row as a run. `where`: for messages, "results.csv, line 12" """
  where: str
  input: str | None
  config: dict[str, Any]
  metrics: dict[str, Any]
  metadata: dict[str, Any]
  params: dict[str, Any]


@dataclass
class Columns:
  """What the columns of a table became, to say it"""
  metrics: list[str] = field(default_factory=list)
  metadata: list[str] = field(default_factory=list)
  params: list[str] = field(default_factory=list)
  notes: list[str] = field(default_factory=list)


# --- cells ---------------------------------------------------------------------------------------------------------
_UNITS = (
  # time, frequency, data, lengths and what is made of them; SI prefixes are added below
  's', 'sec', 'min', 'h', 'd', 'Hz', 'B', 'b', 'bit', 'bits', 'byte', 'bytes', 'bps', 'm', 'g', 't', 'K', '°C', 'C', '°F',
  'V', 'A', 'W', 'Wh', 'J', 'eV', 'N', 'Nm', 'Pa', 'bar', 'psi', 'Ω', 'ohm', 'F', 'H', 'T', 'mol', 'M', 'L', 'l', 'cal', 'lx', 'lm', 'cd',
  '%', '‰', 'dB', 'dBm', 'dBFS', 'dBc', 'dBi', '°', 'deg', 'rad', 'px', 'pixels', 'fps', 'bpp', 'bpm', 'rpm', 'ppm', 'ppb', 'Å', 'mmHg',
  'ops', 'req', 'tokens', 'frames', 'iter', 'cycles', '€', '$', 'USD', 'EUR', 'bp', 'bps', 'pp', 'ΔE',
)
_PREFIXES = ('', 'k', 'M', 'G', 'T', 'P', 'm', 'u', 'µ', 'μ', 'n', 'p', 'f', 'a', 'c', 'd', 'h', 'Ki', 'Mi', 'Gi', 'Ti')
_KNOWN_UNITS = frozenset(prefix + unit for unit in _UNITS for prefix in _PREFIXES)
_HEADER_UNIT = re.compile(r'^(?P<name>.*\S)\s*(?:\((?P<round>[^()\[\]]{1,20})\)|\[(?P<square>[^()\[\]]{1,20})\])$')


def _is_unit(text: str) -> bool:
  """"ms", "MB/s", "m/s^2", "J/m²"... but not "macro" or "small", which often follow a metric's name too"""
  parts = re.split(r'[/·*\s]+', text.strip())
  return all(re.sub(r'(\^?-?\d|[²³⁻¹]+)$', '', part) in _KNOWN_UNITS or part == '1' for part in parts) and any(part != '1' for part in parts)


def split_unit(header: str) -> tuple[str, str | None]:
  """The name of a column and its unit: "Latency (ms)" is ("Latency", "ms"), "F1 (macro)" stays as it is"""
  match = _HEADER_UNIT.match(header.strip())
  if match:
    unit = (match['round'] or match['square'] or '').strip()
    if unit and _is_unit(unit):
      return match['name'].strip(), unit
  return header.strip(), None


def is_missing(text: str) -> bool:
  return text.strip().lower() in MISSING


def as_number(text: str, decimal_comma: bool = False) -> float | int | None:
  """A cell as a number (also "93.1%"), None when it isn't one. Infinity isn't: metrics are finite"""
  text = text.strip().removesuffix('%').strip()
  if decimal_comma and re.fullmatch(r'[+-]?\d+,\d+([eE][+-]?\d+)?', text):
    text = text.replace(',', '.')
  # float() also reads 1_000
  if '_' in text:
    return None
  try:
    return int(text)
  except ValueError:
    pass
  try:
    number = float(text)
  except ValueError:
    return None
  return number if math.isfinite(number) else None


def _is_infinite(text: str) -> bool:
  return text.strip().lower().lstrip('+-') in ('inf', 'infinity')


def _typed(text: str, decimal_comma: bool = False) -> Any:
  """The value of a configuration or of metadata: 0.1, 8, true, else a text"""
  text = text.strip()
  number = as_number(text, decimal_comma) if not text.endswith('%') else None
  # 007 and +5 are names
  if number is not None and re.match(r'[+]|-?0\d', text) is None:
    return number
  return BOOLEANS.get(text.lower(), text)


# --- reading -------------------------------------------------------------------------------------------------------
def _delimiter(path: Path, header: str) -> str:
  if path.suffix.lower() in ('.tsv', '.tab'):
    return '\t'
  unquoted = re.sub(r'"[^"]*"', '', header)
  return max(DELIMITERS, key=unquoted.count)


def read_table(path: Path) -> Table:
  """A CSV or TSV file with a header. Commas, tabs, semicolons and | are recognized from the header"""
  try:
    text = path.read_text(encoding='utf-8-sig')
  except (OSError, UnicodeDecodeError) as e:
    raise TableError(f"{path}: can't read it as a table: {e}") from None
  header = next((line for line in text.splitlines() if line.strip()), '')
  if not header:
    raise TableError(f"{path} is empty")
  reader = csv.reader(io.StringIO(text, newline=''), delimiter=_delimiter(path, header), strict=True)
  names: list[str] | None = None
  rows, lines = [], []
  last_line = 0
  try:
    for cells in reader:
      line, last_line = last_line + 1, reader.line_num
      if not any(cell.strip() for cell in cells):
        continue
      if names is None:
        names = [cell.strip() for cell in cells]
        continue
      if len(cells) > len(names) and any(cell.strip() for cell in cells[len(names):]):
        raise TableError(f"{path}, line {line}: {len(cells)} cells, and the header has {len(names)} columns")
      # columns without a name (pandas writes its index in one) are left out, cells missing at the end are empty
      rows.append({name: cells[i].strip() if i < len(cells) else '' for i, name in enumerate(names) if name})
      lines.append(line)
  except csv.Error as e:
    raise TableError(f"{path}, line {reader.line_num}: {e}") from None
  columns = [name for name in names or [] if name]
  twice = sorted({name for name in columns if columns.count(name) > 1})
  if twice:
    raise TableError(f"{path} has several columns named {twice[0]}: rename them")
  if not rows:
    raise TableError(f"{path} has no rows under its header")
  return Table(path, columns, rows, lines)


def column_names(values: Sequence[str], table: Table, option: str) -> list[str]:
  """--input-from "Subset,Type", or the option repeated: the columns' names. A column with a comma in its name is found too"""
  names: list[str] = []
  for value in values:
    names.extend([value.strip()] if value.strip() in table.columns else [part.strip() for part in value.split(',') if part.strip()])
  for name in names:
    if name not in table.columns:
      raise TableError(f"{option} {name}: {table.path} has no such column. Its columns: {', '.join(table.columns)}")
  return list(dict.fromkeys(names))


def keep_rows(table: Table, where: Sequence[str]) -> Table:
  """The rows that match every --where COLUMN=VALUE. The same column given twice: either value"""
  wanted: dict[str, set[str]] = {}
  for condition in where:
    column, separator, value = condition.partition('=')
    if not separator:
      raise TableError(f"--where {condition}: give a column and its value, like --where Filter=PASS")
    [column] = column_names([column.strip()], table, '--where') or ['']
    wanted.setdefault(column, set()).add(value.strip())
  kept = [i for i, row in enumerate(table.rows) if all(row[column] in values for column, values in wanted.items())]
  if not kept:
    raise TableError(f"{table.path}: no row has {' and '.join(where)}")
  return Table(table.path, table.columns, [table.rows[i] for i in kept], [table.lines[i] for i in kept])


# --- rows as runs --------------------------------------------------------------------------------------------------
def rows_as_runs(table: Table, *, input_from: Sequence[str] = (), config_from: Sequence[str] = (), metadata_from: Sequence[str] = ()) -> tuple[list[RowRun], Columns]:
  """The table's rows as runs, and what its columns became. The module's docstring says which gives what"""
  named = [*input_from, *config_from, *metadata_from]
  for name in named:
    if named.count(name) > 1:
      raise TableError(f"The column {name} is named twice, in --input-from, --config-from or --metadata-from: it gives one of them")
  decimal_comma = _uses_decimal_commas(table)
  found = Columns()

  metrics: dict[str, tuple[str, str | None]] = {}  # column -> the metric's name and suffix
  texts: list[str] = []
  for column in table.columns:
    if column in named:
      continue
    values = [row[column] for row in table.rows if not is_missing(row[column])]
    numbers = [value for value in values if as_number(value, decimal_comma) is not None or _is_infinite(value)]
    if not values:
      found.notes.append(f"{column} has no values: left out")
    elif len(numbers) == len(values):
      name, unit = split_unit(column)
      if unit is None and all(value.endswith('%') for value in values):
        unit = '%'
      metrics[column] = (name, unit if unit in (None, '%', '°') else f" {unit}")
      if any(_is_infinite(value) for value in values):
        found.notes.append(f"{column} has infinite values: metrics are finite, those runs don't have it")
    elif all(value.lower() in BOOLEANS for value in values):
      metrics[column] = (column, None)
    else:
      texts.append(column)
      if 2 * len(numbers) > len(values):
        text = next(value for value in values if value not in numbers)
        found.notes.append(f"{column} has texts among its numbers, like {text!r}: it isn't a metric")
  # "time (s)" and "time (ms)" are two metrics: they keep their whole name
  names = [name for name, _ in metrics.values()]
  metrics = {column: (name if names.count(name) == 1 else column, suffix) for column, (name, suffix) in metrics.items()}

  inputs = [_input(row, table, i, input_from) for i, row in enumerate(table.rows)]
  # a text that changes between two rows of an input isn't the input's
  of_input: dict[tuple[str, str | None], str] = {}
  params = {column for column in texts for i, row in enumerate(table.rows) if of_input.setdefault((column, inputs[i]), row[column]) != row[column]}
  found.metrics = [name for name, _ in metrics.values()]
  found.metadata = [*metadata_from, *(column for column in texts if column not in params)]
  found.params = [column for column in texts if column in params]

  def typed(row: Mapping[str, str], columns: Collection[str]) -> dict[str, Any]:
    return {column: _typed(row[column], decimal_comma) for column in columns if not is_missing(row[column])}
  runs = []
  for i, row in enumerate(table.rows):
    values: dict[str, Any] = {}
    for column, (name, suffix) in metrics.items():
      value = as_number(row[column], decimal_comma)
      if value is None:
        if row[column].lower() in BOOLEANS:
          values[name] = BOOLEANS[row[column].lower()]
      else:
        values[name] = Metric(value, suffix=suffix) if suffix else value
    runs.append(RowRun(where=f"{table.path}, line {table.lines[i]}", input=inputs[i], config=typed(row, config_from), metrics=values,
                       metadata=typed(row, found.metadata), params=typed(row, found.params)))
  return runs, found


def _uses_decimal_commas(table: Table) -> bool:
  """0,93: what spreadsheets save where the comma is the decimal separator, with other delimiters"""
  cells = [cell for row in table.rows[:1000] for cell in row.values()]
  return any(re.fullmatch(r'[+-]?\d+,\d+', cell) for cell in cells) and not any(re.fullmatch(r'[+-]?\d*\.\d+', cell) for cell in cells)


def _input(row: Mapping[str, str], table: Table, index: int, columns: Sequence[str]) -> str | None:
  for column in columns:
    if not row[column]:
      raise TableError(f"{table.path}, line {table.lines[index]}: no {column}, which names the run (--input-from). Fill it, or keep other rows with --where")
  return '/'.join(row[column] for column in columns) or None


def check_different(runs: Sequence[RowRun], tables: Sequence[Table]) -> None:
  """Two rows with the same input and configuration would be one run, that the last replaces: says which columns tell them apart"""
  seen: dict[str, int] = {}
  for i, run in enumerate(runs):
    first = seen.setdefault(repr((run.input, run.config)), i)
    if first == i:
      continue
    rows = [row for table in tables for row in table.rows]
    same = [row for other, row in enumerate(rows) if (runs[other].input, runs[other].config) == (run.input, run.config)]
    differ = [column for column in rows[i] if len({row.get(column) for row in same}) > 1 and
              any(row.get(column) and not is_missing(row[column]) and as_number(row[column]) is None for row in same)]
    named = ' '.join(part for part in (run.input or '', str(run.config) if run.config else '') if part)
    message = f"{len(same)} rows would be the same run{f', {named}' if named else ''}: {runs[first].where} and {run.where.rpartition(', ')[2]}{' and others' if len(same) > 2 else ''}. "
    if not named:
      message += "Say which columns name the runs with --input-from, or tell them apart with --config-from."
      texts = [column for column in rows[i] if any(not is_missing(row[column]) and as_number(row[column]) is None for row in rows if column in row)]
      message += f" Columns with texts: {', '.join(texts)}." if texts else f" Columns: {', '.join(rows[i])}."
    elif differ:
      example = f"--where '{differ[0]}={rows[first][differ[0]]}'"
      message += f"They differ by {', '.join(differ)}: add what tells them apart to --input-from or --config-from (numbers too, like a seed), or keep some of the rows, like {example}."
    else:
      message += "Add the column that tells them apart, a seed or a repetition, to --config-from."
    raise TableError(message)
