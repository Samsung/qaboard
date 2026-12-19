// Files recognized by their names: the same names as `qa upload` and `qa mcp` (tests/test_junit.py, test_series.py,
// test_flamegraphs.py), from one list
import fs from 'fs';
import path from 'path';

import { is_junit, is_test_report, is_allure_result, is_benchmarks, is_flame_graph, is_audio, is_transcript, is_recording, is_volume } from '../fileTypes';
import { is_series } from '../series/series';

const names = JSON.parse(fs.readFileSync(path.join(import.meta.dirname, '../../../../tests/fixtures/file-types.json'), 'utf8'));

describe.each([['junit', is_junit], ['test_report', is_test_report], ['allure_result', is_allure_result], ['benchmarks', is_benchmarks], ['flame_graph', is_flame_graph], ['series', is_series]])('%s files', (kind, is_kind) => {
  it.each(names[kind].yes)('%s is one', name => expect(is_kind(name)).toBe(true));
  it.each(names[kind].no)("%s isn't", name => expect(is_kind(name)).toBe(false));
});

describe('audio files', () => {
  it.each(['speech.wav', 'media/audio/step-0012.WAV', 'a.mp3', 'a.flac', 'a.ogg', 'a.oga', 'a.opus', 'a.m4a', 'a.aac'])('%s is one', name => expect(is_audio(name)).toBe(true));
  // Ogg and WebM videos stay videos
  it.each(['a.ogv', 'a.webm', 'a.mp4', 'wav.txt', 'a.wav.json', '', undefined])("%s isn't", name => expect(is_audio(name)).toBe(false));
});

describe('transcripts', () => {
  it.each(['transcript.json', 'out/Transcript.json', 'agent.transcript.jsonl', 'task-3_transcripts.ndjson'])('%s is one', name => expect(is_transcript(name)).toBe(true));
  // the example's transcript.txt stays text; Inspect's logs need `type: transcript`
  it.each(['transcript.txt', 'mytranscript.json', 'transcript.json.bak', '2026-11-27T14-00-24_fleet_abc.json', '', undefined])("%s isn't", name => expect(is_transcript(name)).toBe(false));
});

describe('robotics recordings', () => {
  it.each(['recording.mcap', 'out/drive.MCAP', 'run.rrd', 'a/b/sim.rrd'])('%s is one', name => expect(is_recording(name)).toBe(true));
  // ROS 1 bags and ROS 2's SQLite bags aren't read: they need `mcap convert`
  it.each(['drive.bag', 'drive.db3', 'recording.mcap.json', 'mcap', '', undefined])("%s isn't", name => expect(is_recording(name)).toBe(false));
});

describe('volumes', () => {
  it.each(['volume.nii', 'volume.nii.gz', 'out/labels.truth.NII.GZ', 'case-12/ct.nii'])('%s is one', name => expect(is_volume(name)).toBe(true));
  // NIfTI pairs and other formats aren't read
  it.each(['volume.hdr', 'volume.img', 'volume.nrrd', 'volume.nii.json', 'nii', 'scan.gz', '', undefined])("%s isn't", name => expect(is_volume(name)).toBe(false));
});
