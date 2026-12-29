import { fireEvent, render, renderHook, screen } from "@testing-library/react";

import night from "../../../../tests/scripts/point_of_view/cases/night-regressions-and-crashes.json";
import { PointOfView, PointOfViewText, usePointOfView } from "../PointOfView";
import { comparison_of } from "./cases";

const view = {
  tone: 'mixed', failures: '', text: 'Overshoot got worse. <img src=x onerror=alert(1)>', details: ['PSNR improved'],
  start: { run_id: 'abc', name: 'edge.png', what: 'Overshoot +6.8 pts' },
};
const ask = (comparison, changes) => renderHook(() => usePointOfView({ ...comparison, ...changes })).result.current;

test('its own box: the text as text, one run to start with, the details folded', () => {
  render(<PointOfView view={view}/>);
  expect(screen.getByText(/Overshoot got worse\. <img/)).toBeInTheDocument();
  expect(document.querySelector('img')).toBeNull();
  expect(screen.getByRole('button', { name: 'edge.png' })).toBeInTheDocument();
  expect(screen.queryByText('PSNR improved')).toBeNull();
  fireEvent.click(screen.getByText('Details'));
  expect(screen.getByText('PSNR improved')).toBeInTheDocument();
});

test('in the box of the failed runs: which are new, no run to start with', () => {
  render(<PointOfViewText view={{ ...view, failures: 'They worked in main.', text: 'Halo got worse.' }}/>);
  expect(screen.getByText('They worked in main. Halo got worse.')).toBeInTheDocument();
  expect(screen.queryByText('edge.png')).toBeNull();
});

test('about the runs of one project, once both sides are there, and not of a batch compared with itself', () => {
  const comparison = comparison_of(night);
  const { selected, new_commit, ref_commit } = comparison;
  expect(ask(comparison)).toMatchObject({ failures: 'They worked in the reference.', about: null });
  expect(ask(comparison, { labels: { reference: 'v2.4.0' } }).failures).toBe('They worked in v2.4.0.');
  expect(ask(comparison, { labels: { new: 'new', reference: 'v2.4.0' } }).versus).toBe('new vs v2.4.0');
  expect(ask(comparison, { selected: { ...selected, ref_project: 'a/c' } })).toBeNull();
  expect(ask(comparison, { ref_commit: { ...ref_commit, is_loaded: false } })).toBeNull();
  expect(ask(comparison, { ref_commit: new_commit })).toBeNull();
});

test('with a filter, about the runs shown: their numbers, and no run is gone', () => {
  const day = ask(comparison_of(night, { filter: 'day/' })), at_night = ask(comparison_of(night, { filter: 'night/' }));
  expect(at_night.about).toBeGreaterThan(1);
  expect(at_night.text).toMatch(/got worse/);
  expect(day?.text).not.toBe(at_night.text);
  expect(at_night.text).not.toMatch(/gone/);
  render(<PointOfView view={at_night}/>);
  expect(screen.getByText(`Of the ${at_night.about} runs shown:`)).toBeInTheDocument();
  // a single run: its card says as much
  expect(ask(comparison_of(night, { filter: 'night/iso1600_01.txt' }))).toBeNull();
});
