// Files of events, read and compared like Python does (qaboard/events.py): the same fixtures as tests/test_events.py
import fs from 'fs';
import path from 'path';

import { compare_events, format_duration, format_time, is_changed, is_events_file, parse_events, with_repeats_folded } from '../events/events';

const folder = path.join(import.meta.dirname, '../../../../tests/fixtures/events');
const read = name => fs.readFileSync(path.join(folder, name), 'utf8');
const expected = JSON.parse(read('expected.json'));
const event = (time, name = 'planner', severity = 'error', text) => ({ time, name, severity, ...(text && { text }) });

describe('files of events', () => {
  it.each(Object.entries(expected.events))('%s', (name, events) => {
    expect(parse_events(read(name))).toEqual(events);
    expect(is_events_file(read(name))).toBe(events !== null);
  });

  it('without events: a run where nothing happened', () => {
    expect(parse_events('')).toEqual([]);
    expect(parse_events('\n\n')).toEqual([]);
    expect(is_events_file('')).toBe(true);
  });

  it('leaves out the fields of the wrong type', () => {
    expect(parse_events(JSON.stringify({ time: 1, name: 'a', severity: 'ERROR', text: 5, duration: -1, count: 2.5 }))).toEqual([event(1, 'a')]);
    expect(parse_events('{"time": true, "name": "a"}\n{"time": 1, "name": " "}')).toBeNull();
  });
});

describe('compared with the reference', () => {
  it('like Python', () => {
    const compared = compare_events(parse_events(read('new.events.jsonl')), parse_events(read('reference.events.jsonl')));
    expect(compared.new.map(e => [e.time, e.name])).toEqual(expected.compare.new);
    expect(compared.gone.map(e => [e.time, e.name])).toEqual(expected.compare.gone);
    expect(compared.pairs.map(([e, was]) => [e.time, was.time, e.name])).toEqual(expected.compare.pairs);
  });

  it.each(expected.compare_texts.map(data => [data.case, data]))('texts, like Python: %s', (_, data) => {
    const [added, reference] = [data.new, data.reference].map(events => events.map(([time, text]) => event(time, 'collision', data.severity, text)));
    const compared = compare_events(added, reference);
    const times = pairs => pairs.map(pair => pair.map(e => e.time));
    expect(times(compared.pairs)).toEqual(data.pairs);
    expect(times(compared.pairs.filter(pair => is_changed(...pair)))).toEqual(data.changed);
    expect([compared.new.map(e => e.time), compared.gone.map(e => e.time)]).toEqual([data.added ?? [], data.gone ?? []]);
  });

  it('pairs the closest first, whatever their number', () => {
    const { new: added, gone, pairs } = compare_events([event(10), event(50), event(90)], [event(52)]);
    expect([added.map(e => e.time), gone, pairs.map(pair => pair.map(e => e.time))]).toEqual([[10, 90], [], [[50, 52]]]);
    // 11 is closer to 12 than to 9: then 9 is with what is left
    expect(compare_events([event(9), event(12)], [event(0), event(11)]).pairs.map(pair => pair.map(e => e.time))).toEqual([[9, 0], [12, 11]]);
  });

  it('like trying all the pairs', () => {
    let seed = 5;
    const rand = n => (seed = (seed * 1103515245 + 12345) % 2147483648) % n;
    for (let round = 0; round < 50; round++) {
      const [times, times_ref] = [0, 1].map(() => [...new Set(Array.from({ length: rand(12) }, () => rand(1e6)))].sort((a, b) => a - b));
      const [left, left_ref, pairs] = [[...times], [...times_ref], []];
      while (left.length && left_ref.length) {
        const [a, b] = left.flatMap(a => left_ref.map(b => [a, b])).reduce((best, pair) => Math.abs(pair[0] - pair[1]) < Math.abs(best[0] - best[1]) ? pair : best);
        pairs.push([a, b]);
        left.splice(left.indexOf(a), 1);
        left_ref.splice(left_ref.indexOf(b), 1);
      }
      const compared = compare_events(times.map(t => event(t)), times_ref.map(t => event(t)));
      expect(compared.pairs.map(pair => pair.map(e => e.time))).toEqual(pairs.sort((a, b) => a[0] - b[0]));
      expect([compared.new.map(e => e.time), compared.gone.map(e => e.time)]).toEqual([left, left_ref]);
    }
  });

  it.each([['without a text', () => undefined], ['with a few', i => 'abc'[i % 3]], ['with one each', i => String.fromCharCode(0x4e00 + i)]])('thousands of the same name, %s', (_, text_of) => {
    const make = (length, shift, next) => Array.from({ length }, (_, i) => event(i + shift, 'planner', 'error', text_of(i + next)));
    const { pairs, gone } = compare_events(make(20000, 0, 0), make(20001, 0.4, 1));
    expect([pairs.length, gone.length]).toEqual([20000, 1]);
  });
});

it('folds the events that repeat, up to three of them stay apart', () => {
  const rows = [1, 2, 3, 4].map(time => ({ event: event(time), change: 'new' }));
  const others = [{ event: event(2.5, 'collision'), change: 'new' }, { event: event(0), change: 'gone' }];
  expect(with_repeats_folded([...rows, ...others]).map(row => [row.event.time, row.rows?.length])).toEqual([[0, undefined], [1, 4], [2.5, undefined]]);
  expect(with_repeats_folded(rows.slice(1))).toHaveLength(3);
});

it('writes times that align', () => {
  expect([0, 12.4, 59.96, 754.32, -1.2, 3723].map(t => format_time(t))).toEqual(['00:00.0', '00:12.4', '01:00.0', '12:34.3', '−00:01.2', '1:02:03.0']);
  expect(format_time(12.4, true)).toBe('0:00:12.4');
  expect([0.004, 0.25, 3.2, 125, 119.7].map(format_duration)).toEqual(['4 ms', '0.3 s', '3.2 s', '2 min 5 s', '2 min 0 s']);
});
