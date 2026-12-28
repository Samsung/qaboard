"""Trajectories: the same reading as the web app's (webapp/src/viewers/slam/__tests__/poses.test.js), and what `qa mcp` says of them"""
import json
import math
import unittest
from pathlib import Path

from qaboard.evidence import outputs as evidence_outputs
from qaboard.trajectories import at_times, from_start, is_trajectory, parse_trajectory

FIXTURES = Path(__file__).parent / 'fixtures'
TRAJECTORIES = FIXTURES / 'trajectories'


def read(name):
  return parse_trajectory((TRAJECTORIES / name).read_text(encoding='utf-8'))


class TestTrajectories(unittest.TestCase):
  def test_names(self):
    names = json.loads((FIXTURES / 'file-types.json').read_text(encoding='utf-8'))['trajectory']
    self.assertEqual([n for n in names['yes'] if not is_trajectory(n)], [])
    self.assertEqual([n for n in names['no'] if is_trajectory(n)], [])

  def test_reads_files_like_the_web_app(self):
    expected = json.loads((TRAJECTORIES / 'expected.json').read_text(encoding='utf-8'))
    self.assertEqual(set(expected), {f.name for f in TRAJECTORIES.iterdir()} - {'expected.json'})
    for name, trajectory in expected.items():
      with self.subTest(name):
        if trajectory is None:
          with self.assertRaises(ValueError):
            read(name)
          continue
        found = read(name)
        self.assertEqual((found.kind, found.t, found.values), (trajectory['kind'], trajectory['t'], trajectory['values']))

  def test_times_from_the_new_runs_start(self):
    new, truth = read('estimate.tum'), read('truth.tum')
    self.assertEqual(from_start(truth, new).t, [-0.5, 0, 0.5, 1, 1.5])
    # from 0, when the estimate has its recording's date
    self.assertEqual(from_start(read('cut.tum'), new).t, [0, 1])

  def test_values_between_poses(self):
    self.assertEqual(at_times([0, 1, 3], [0, 10, 30], [-1, 0, 0.5, 2, 3, 4]), [None, 0, 5, 20, 30, None])
    self.assertEqual(at_times([1, 0, math.nan], [10, 0, 5], [0.5]), [5])


class TestEvidence(unittest.TestCase):
  context = evidence_outputs.Context('estimate.tum', None)

  def compare(self, new, ref=None):
    return evidence_outputs.FORMATS['trajectory'].compare(read(new), read(ref) if ref else None, self.context)

  def test_types(self):
    self.assertEqual(evidence_outputs.output_type('out/estimate.tum', []).kind, 'trajectory')
    self.assertEqual(evidence_outputs.output_type('poses.txt', [{'path': 'poses.txt', 'type': '6dof/txt'}]).kind, 'trajectory')

  def test_against_the_reference(self):
    table = self.compare('estimate.tum', 'estimate.tum')
    self.assertIn('5 poses over 2.000 s, a path of', table.summary[0])
    self.assertEqual(table.summary[1], "The same positions as the reference's, at the same time.")
    self.assertEqual({row.verdict for row in table.rows}, {'same'})
    table = self.compare('estimate.tum', 'truth.tum')
    self.assertRegex(table.summary[1], r'^Distance to the reference at the same time: 1\.\d+ on average, at most 1\.\d+ at 1.500 s\.$')
    self.assertEqual([row.cells[0] for row in table.rows][:3], ['x', 'y', 'z'])
    self.assertEqual({row.verdict for row in table.rows[:3]}, {'changed'})
    self.assertEqual([chart['name'] for chart in table.charts], ['x', 'y', 'z', 'q_x'])

  def test_without_times(self):
    self.assertEqual(self.compare('kitti.txt', 'kitti.txt').summary[1], "The same positions as the reference's, at the same pose.")
    moved = parse_trajectory('1 0 0 0 0 1 0 0 0 0 1 0\n1 0 0 1 0 1 0 1 0 0 1 2\n')
    table = evidence_outputs.FORMATS['trajectory'].compare(moved, read('kitti.txt'), self.context)
    self.assertEqual(table.summary[1], 'Distance to the reference at the same pose: 0.25 on average, at most 0.5 at pose 1.')

  def test_alone(self):
    table = self.compare('kitti.txt')
    self.assertEqual(table.rows[0].cells, ['x', '0', '2.000', '0', '2.000'])

  def test_files_without_poses(self):
    for name in ('empty.tum', 'notes.tum'):
      with self.assertRaises(ValueError):
        evidence_outputs.parse_trajectory_file((TRAJECTORIES / name).read_bytes(), self.context)


if __name__ == '__main__':
  unittest.main()
