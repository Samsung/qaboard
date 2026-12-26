import fs from "fs";
import path from "path";
import { describe, expect, it } from "vitest";

import { from_start, parse_poses } from "../poses";

// tests/test_trajectories.py reads the same files
const folder = path.join(import.meta.dirname, '../../../../../tests/fixtures/trajectories');
const read = name => parse_poses(fs.readFileSync(path.join(folder, name), 'utf8'));
const expected = JSON.parse(fs.readFileSync(path.join(folder, 'expected.json'), 'utf8'));

describe('parse_poses', () => {
  it.each(Object.entries(expected).filter(([, trajectory]) => trajectory))('reads %s', (name, { kind, t, values }) => {
    const poses = read(name);
    expect(poses).toMatchObject({ kind, t, values });
    expect([...poses.columns].sort()).toEqual(Object.keys(values).sort());
  });

  it.each(Object.keys(expected).filter(name => !expected[name]))("%s isn't a trajectory", name => {
    expect(() => read(name)).toThrow(/numbers/);
  });

  it('puts the positions of TUM files at the top: the last axes', () => {
    expect(read('estimate.tum').columns).toEqual(['q_w', 'q_z', 'q_y', 'q_x', 'z', 'y', 'x']);
  });
});

describe('from_start', () => {
  const poses = read('estimate.tum');
  it("counts the seconds since the new run's first pose", () => {
    expect(from_start(poses, poses).t).toEqual([0, 0.5, 1, 1.5, 2]);
    expect(from_start(read('truth.tum'), poses).t).toEqual([-0.5, 0, 0.5, 1, 1.5]);
  });
  it('starts files about another time at their own first pose', () => {
    expect(from_start(read('cut.tum'), poses).t).toEqual([0, 1]);
  });
  it('keeps the times of the other formats', () => {
    expect(from_start(read('poses.tsv'), poses).t).toEqual([0.1, 0.2]);
    expect(from_start(undefined, poses)).toBeUndefined();
  });
});
