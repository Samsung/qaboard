// A page with the list of events alone, for its development: npm start, then open /events-viewer.html
// Two missions of a warehouse robot, before and after a change of its planner. ?case=
// - (none): a new collision and what it caused, a timeout that is gone, and a stack that warns a lot
// - changed: an error of the same name isn't the same one, and another says the same. same: nothing changed. fewer: only better. single: no reference. missing: the reference has no such file
// - empty: no events. warnings: only warnings. repeats: the planner fails 100 times. many: 1,000 new events
// - long: long names and texts, a mission of hours. text: another file of this name
// ?dark for the dark theme, ?width=420 for a narrow run card, ?moment=48.2 for a link to an event, ?warnings to click it,
// ?new=<url>&ref=<url> for your own files (e.g. in webapp/public/)
import { StrictMode, useState } from 'react';
import { createRoot } from 'react-dom/client';
import { Classes } from '@blueprintjs/core';
import "normalize.css";
import "@blueprintjs/core/lib/css/blueprint.css";
import "../../App.css";

import { EventsList } from './EventsList';
import { side_color } from '../../design/sideColors';

const params = new URLSearchParams(window.location.search);
if (params.has('dark')) document.documentElement.classList.add(Classes.DARK);

const event = (time, severity, name, text, more) => ({ time: Math.round(time * 10) / 10, name, severity, ...(text && { text }), ...more });
// deterministic: the pictures of the docs don't change at each run
const random = seed => () => {
  seed = (seed * 1103515245 + 12345) % 2147483648;
  return seed / 2147483648;
};

// What both missions log: the robot leaves its dock, picks two pallets, and warns about its wheels and its lidar
const mission = (shift, seed) => {
  const rand = random(seed);
  const warnings = Array.from({ length: 38 }, (_, i) => {
    const [name, text] = [
      ['amcl', 'laser scan 0.12 s behind the odometry'], ['controller_server', 'control loop missed its rate of 20 Hz: 17.4 Hz'],
      ['wheel_odometry', 'slip on the left wheel'], ['local_costmap', 'message dropped: older than the transform cache'],
    ][Math.floor(rand() * 4)];
    return event(Math.round((4 + i * 4.6 + rand() * 3) * 10) / 10, 'warning', name, text, rand() < 0.3 ? { count: 2 + Math.floor(rand() * 9) } : {});
  });
  return [
    event(2.1 + shift, 'info', 'undocked'),
    event(41.6 + shift, 'info', 'picked', 'pallet_7 at B-12'),
    event(63.4 + shift, 'error', 'gripper', 'no vacuum on cup 3', { duration: 1.4 }),
    event(97.9 + shift, 'info', 'dropped', 'pallet_7 at dock 2'),
    ...warnings,
  ];
};
const reference = [
  ...mission(0, 7),
  event(88.7, 'error', 'lidar_front', 'timeout, no scan', { duration: 1.0 }),
  event(176.2, 'info', 'docked'),
];
const after = [
  ...mission(0.8, 7).filter((_, i) => i !== 9),
  event(118.3, 'error', 'planner_server', 'no path to C-04 found', { count: 14, duration: 3.2 }),
  event(121.7, 'error', 'collision', 'with pallet_3, front left bumper'),
  event(121.9, 'error', 'safety_stop', 'bumper pressed', { duration: 22.5 }),
  event(120.2, 'warning', 'local_costmap', 'obstacle inside the footprint'),
];

const CASES = {
  changed: () => [
    [...mission(0.8, 7), event(121.7, 'error', 'collision', 'with a person, front left bumper')],
    [...mission(0, 7), event(58.2, 'error', 'collision', 'with pallet_3, front left bumper')],
  ],
  same: () => [mission(0.8, 7), mission(0, 7)],
  fewer: () => [mission(0.8, 7), reference],
  single: () => [after, null],
  missing: () => [after, null],
  empty: () => [[], []],
  warnings: () => [after.filter(e => e.severity === 'warning'), null],
  repeats: () => [[...after, ...Array.from({ length: 100 }, (_, i) => event(20 + i * 1.5, 'error', 'planner_server', `no path to C-0${i % 9} found`, { count: 1 + i % 4 }))], reference],
  many: () => [Array.from({ length: 1000 }, (_, i) => event(i * 0.7, 'error', `node_${i % 400}`, `lost message ${i}`)), []],
  long: () => [[...after, event(9321.5, 'error', 'warehouse/fleet_manager/traffic_negotiation_server_node',
    'the negotiation with robots amr-07, amr-12 and amr-31 for the crossing between aisles C and D ended without an agreement after 3 rounds: every robot waits for the others, and the mission is given back to the fleet manager')], reference],
  text: () => [[{ type: 'click', at: '2026-12-01T10:00:00Z' }], null],
};
const jsonl = events => events && events.map(event => `${JSON.stringify(event)}\n`).join('');
const get = url => fetch(url).then(r => r.ok ? r.text() : Promise.reject(new Error(`${url}: ${r.status}`)));
const [text, ref_text] = params.has('new')
  ? await Promise.all([get(params.get('new')), params.has('ref') ? get(params.get('ref')) : null])
  : (CASES[params.get('case')] ?? (() => [after, reference]))().map(jsonl);

const labels = {
  new: params.get('new_label') ?? 'planner/shorter-paths', reference: params.get('ref_label') ?? 'main',
  colors: { new: side_color(0), reference: side_color(1) },
};
const Page = () => {
  const [moment, setMoment] = useState(params.has('moment') ? Number(params.get('moment')) : undefined);
  return <div style={{ padding: 16, maxWidth: Number(params.get('width')) || 960, boxSizing: 'border-box', margin: '0 auto', background: 'var(--qa-background)', minHeight: '100vh' }}>
    <h4 className={Classes.HEADING} style={{ margin: '0 0 4px', fontSize: 14 }}>Events</h4>
    <EventsList text={text} ref_text={ref_text} labels={labels} moment={moment} onMoment={setMoment} missing_reference={params.get('case') === 'missing'} fallback={message => <p>Not events: {message}.</p>}/>
  </div>;
};
createRoot(document.getElementById('root')).render(<StrictMode><Page/></StrictMode>);
