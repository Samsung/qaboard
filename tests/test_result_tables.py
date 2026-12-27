"""
Tests for qaboard/result_tables.py: tables of results as runs, for `qa upload --each-row`. The command itself, with a
server: tests/test_upload_command.py.
"""
import json
import tempfile
import unittest
from pathlib import Path

from qaboard.metrics import Metric
from qaboard.result_tables import TableError, check_different, column_names, keep_rows, read_table, rows_as_runs, split_unit

# A few rows and columns of the extended.csv that hap.py writes, https://github.com/Illumina/hap.py/blob/master/doc/happy.md
HAPPY = """Type,Subtype,Subset,Filter,Genotype,QQ.Field,QQ,METRIC.Recall,METRIC.Precision,TRUTH.TOTAL,TRUTH.FN
SNP,*,*,ALL,*,QUAL,*,0.981,0.97,4000,76
SNP,*,*,PASS,*,QUAL,*,0.971,0.99,4000,116
SNP,*,GC>70,PASS,*,QUAL,*,0.691,0.99,97,30
INDEL,*,GC>70,PASS,*,QUAL,*,,NA,0,0
"""


class TestResultTables(unittest.TestCase):
  def table(self, text, name='results.csv', encoding='utf-8'):
    folder = tempfile.TemporaryDirectory()
    self.addCleanup(folder.cleanup)
    path = Path(folder.name) / name
    path.write_bytes(text.encode(encoding))
    return read_table(path)

  def test_a_benchmark_by_stratum(self):
    table = keep_rows(self.table(HAPPY), ['Filter=PASS'])
    runs, columns = rows_as_runs(table, input_from=['Subset', 'Type'])
    check_different(runs, [table])
    self.assertEqual([run.input for run in runs], ['*/SNP', 'GC>70/SNP', 'GC>70/INDEL'])
    self.assertEqual(runs[1].metrics, {'METRIC.Recall': 0.691, 'METRIC.Precision': 0.99, 'TRUTH.TOTAL': 97, 'TRUTH.FN': 30})
    # no indel there: no recall, rather than a recall of 0
    self.assertEqual(runs[2].metrics, {'TRUTH.TOTAL': 0, 'TRUTH.FN': 0})
    # texts that are the same for all the rows of an input describe it
    self.assertEqual(runs[1].metadata, {'Subtype': '*', 'Filter': 'PASS', 'Genotype': '*', 'QQ.Field': 'QUAL', 'QQ': '*'})
    self.assertEqual((runs[1].config, runs[1].params, columns.params), ({}, {}, []))
    self.assertTrue(runs[2].where.endswith('results.csv, line 5'))

  def test_rows_of_the_same_run_are_refused_with_what_tells_them_apart(self):
    table = self.table(HAPPY)
    runs, _ = rows_as_runs(table, input_from=['Subset', 'Type'])
    with self.assertRaisesRegex(TableError, r"2 rows would be the same run, \*/SNP: .*results.csv, line 2 and line 3. They differ by Filter: .*--where 'Filter=ALL'"):
      check_different(runs, [table])
    with self.assertRaisesRegex(TableError, "4 rows would be the same run: .* and others. Say which columns name the runs with --input-from.*Columns with texts: Type, Subtype"):
      check_different(rows_as_runs(table)[0], [table])
    twice = self.table('scene,psnr\nnight,30\nnight,31\n')
    with self.assertRaisesRegex(TableError, 'a seed or a repetition, to --config-from'):
      check_different(rows_as_runs(twice, input_from=['scene'])[0], [twice])

  def test_a_sweep(self):
    # as pandas writes it: an index without a name
    table = self.table('\tlr\tseed\tcache\tLatency (ms)\tacc\tstable\tnote\n0\t0.1\t0\ttrue\t12.5\t93.1%\ttrue\tok\n1\t0.01\t007\tfalse\t11\t90%\tfalse\tslow start\n\n', 'sweep.tsv')
    runs, columns = rows_as_runs(table, config_from=['lr', 'seed', 'cache'])
    check_different(runs, [table])
    self.assertEqual([(run.input, run.config) for run in runs], [(None, {'lr': 0.1, 'seed': 0, 'cache': True}), (None, {'lr': 0.01, 'seed': '007', 'cache': False})])
    self.assertEqual(runs[0].metrics, {'Latency': 12.5, 'acc': 93.1, 'stable': True})
    self.assertEqual(runs[0].metrics['Latency'].definition, {'suffix': ' ms'})
    self.assertEqual(runs[1].metrics['acc'].definition, {'suffix': '%'})
    # both rows are about the same input: a text that changes from one to the other isn't the input's
    self.assertEqual(([run.params for run in runs], [run.metadata for run in runs], columns.params), ([{'note': 'ok'}, {'note': 'slow start'}], [{}, {}], ['note']))

  def test_units_in_headers(self):
    for header, expected in {
      'Latency (ms)': ('Latency', 'ms'), 'size [MB]': ('size', 'MB'), 'speed (MB/s)': ('speed', 'MB/s'), 'energy (J/m²)': ('energy', 'J/m²'),
      'Error [%]': ('Error', '%'), 'accel (m/s^2)': ('accel', 'm/s^2'), 'gain (dB)': ('gain', 'dB'), 'rate (1/s)': ('rate', '1/s'),
      # not units
      'F1 (macro)': ('F1 (macro)', None), 'AP (IoU=0.5)': ('AP (IoU=0.5)', None), 'AP (small)': ('AP (small)', None), 'runs (1)': ('runs (1)', None),
      '(ms)': ('(ms)', None), 'mAP': ('mAP', None),
    }.items():
      with self.subTest(header):
        self.assertEqual(split_unit(header), expected)
    # two columns whose names only differ by their unit keep it
    runs, columns = rows_as_runs(self.table('x,time (s),time (ms),size (B)\na,1,1000,3\n'), input_from=['x'])
    self.assertEqual(columns.metrics, ['time (s)', 'time (ms)', 'size'])

  def test_missing_infinite_and_mixed_values(self):
    table = self.table('x,a,b,c,empty,name\na,1,NaN,3,,p\nb,-,inf,4,,\nc,2.5,7,timeout,NA,q\n')
    runs, columns = rows_as_runs(table, input_from=['x'])
    self.assertEqual([run.metrics for run in runs], [{'a': 1}, {}, {'a': 2.5, 'b': 7}])
    self.assertEqual(columns.metrics, ['a', 'b'])
    self.assertEqual([run.metadata for run in runs], [{'c': 3, 'name': 'p'}, {'c': 4}, {'c': 'timeout', 'name': 'q'}])
    notes = '\n'.join(columns.notes)
    self.assertIn('b has infinite values', notes)
    self.assertIn("c has texts among its numbers, like 'timeout': it isn't a metric", notes)
    self.assertIn('empty has no values', notes)
    json.dumps([run.metrics for run in runs])

  def test_numbers_that_describe_the_input(self):
    runs, columns = rows_as_runs(self.table('patient,age,error\np1,41,3.2\n'), input_from=['patient'], metadata_from=['age'])
    self.assertEqual((runs[0].metadata, runs[0].metrics, columns.metadata), ({'age': 41}, {'error': 3.2}, ['age']))

  def test_what_spreadsheets_save(self):
    # semicolons, decimal commas, a byte order mark, quotes, Windows' ends of lines, a cell on two lines
    table = self.table('\ufeffscene;psnr;"note; more"\r\nnight;30,5;"a\r\nb"\r\nday;41;x\r\n')
    runs, _ = rows_as_runs(table, input_from=['scene'])
    self.assertEqual([(run.input, run.metrics) for run in runs], [('night', {'psnr': 30.5}), ('day', {'psnr': 41})])
    self.assertEqual(table.lines, [2, 4])
    self.assertEqual(self.table('a|b\n1|2\n').columns, ['a', 'b'])

  def test_columns_named_by_the_options(self):
    table = self.table('"Subset, all",Type,x\na,b,1\n')
    self.assertEqual(column_names(['Subset, all', 'Type'], table, '--input-from'), ['Subset, all', 'Type'])
    self.assertEqual(column_names(['Type, x'], table, '--input-from'), ['Type', 'x'])
    with self.assertRaisesRegex(TableError, '--input-from type: .*no such column. Its columns: Subset, all, Type, x'):
      column_names(['type'], table, '--input-from')
    with self.assertRaisesRegex(TableError, 'named twice'):
      rows_as_runs(table, input_from=['Type'], config_from=['Type'])

  def test_where(self):
    table = self.table('a,b,x\n1,p,1\n1,q,2\n2,p,3\n3,p,4\n')
    self.assertEqual([row['x'] for row in keep_rows(table, ['a=1', 'a=2', 'b=p']).rows], ['1', '3'])
    for where, message in ((['a=9'], 'no row has a=9'), (['a'], 'give a column and its value'), (['z=1'], '--where z: .*no such column')):
      with self.assertRaisesRegex(TableError, message):
        keep_rows(table, where)

  def test_tables_that_cant_be_read(self):
    for text, message in {
      '': 'is empty', 'a,b\n': 'has no rows', 'a,a\n1,2\n': 'several columns named a', 'a,b\n1,2,3\n': 'line 2: 3 cells, and the header has 2',
      'a,b\n"1,2\n': 'line 2',
    }.items():
      with self.subTest(text):
        with self.assertRaisesRegex(TableError, message):
          self.table(text)
    with self.assertRaisesRegex(TableError, 'line 3: no scene, which names the run'):
      rows_as_runs(self.table('scene,x\na,1\n,2\n'), input_from=['scene'])


if __name__ == '__main__':
  unittest.main()
