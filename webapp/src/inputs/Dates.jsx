// The Inputs page's dates, above the metadata: when inputs were recorded, or when their file was modified. A timeline of
// how many there are (a click on a bar keeps its days) above a slider for a range of them, and a calendar to pick a range, with shortcuts. Logic: dates.js.
import { Suspense, lazy, useState } from "react";
import styled from "styled-components";
import { Button, Classes, Colors, ControlGroup, InputGroup, RangeSlider, SegmentedControl } from "@blueprintjs/core";

import { format_local_date, parse_local_date } from "../utils/dateRange";
import { narrow_window_query } from "../narrowWindow";
import { date_kinds, date_shortcuts, default_kind, describe_days, describe_estimated, from_day, parse_days, slid_days, slider_of, stringify_days, timeline, to_day, today } from "./dates";

// ~130 kB, loaded with the first dates
const DateRangeInput = lazy(() => import("../components/DateRangeInput"));

const Section = styled.section`
  .qa-dates-title {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 6px;
    margin-bottom: 6px;
  }
  .qa-dates-title .qa-facet-title {
    margin: 0;
  }
  .qa-dates-title .${Classes.BUTTON} {
    min-height: 20px;
    padding: 0 6px;
    font-size: 12px;
  }
  /* room for the slider's handles, outside of the range: the sidebar cuts what overflows */
  .qa-timeline-box {
    padding: 0 8px;
  }
  .qa-timeline {
    display: flex;
    align-items: stretch;
    gap: 1px;
    height: 44px;
    border-bottom: 1px solid rgba(143, 153, 168, 0.4);
  }
  /* the whole column is the target: bars can be a few pixels high */
  .qa-timeline button {
    flex: 1 1 0;
    min-width: 0;
    display: flex;
    align-items: flex-end;
    padding: 0;
    border: 0;
    background: transparent;
    cursor: pointer;
  }
  .qa-timeline button:disabled {
    cursor: default;
  }
  .qa-timeline button > span {
    width: 100%;
    border-radius: 1px 1px 0 0;
    background: ${Colors.GRAY4};
    opacity: 0.5;
  }
  .qa-timeline button.qa-in-range > span {
    background: ${Colors.BLUE4};
    opacity: 1;
  }
  .qa-timeline button:not(:disabled):hover, .qa-timeline button:focus-visible {
    background: rgba(143, 153, 168, 0.2);
  }
  /* its track is the timeline's axis: the handles are on the bars' edges */
  .${Classes.SLIDER} {
    min-width: 0;
    height: 20px;
    margin-top: 2px;
  }
  .qa-timeline-ends {
    display: flex;
    justify-content: space-between;
    margin: 2px 0 6px;
    font-size: 11px;
  }
  .qa-dates-range {
    display: flex;
    align-items: center;
    gap: 2px;
  }
  .qa-dates-range > .${Classes.CONTROL_GROUP}, .qa-dates-range > .${Classes.POPOVER_TARGET} {
    flex: 1;
    min-width: 0;
  }
  .qa-dates-range .${Classes.INPUT_GROUP} {
    flex: 1 1 0;
    min-width: 0;
  }
  .qa-dates-range input {
    padding: 0 6px;
    font-size: 12px;
  }
`;

const inputs_count = n => `${n.toLocaleString('en')} input${n === 1 ? '' : 's'}`;

const Timeline = ({ days, range: filtered, words, onPick }) => {
  const { unit, bars } = timeline(days);
  // while people drag the slider: its handles. The filter follows once they release it
  const [drag, setDrag] = useState(null);
  if (!bars.length) return null;
  const range = drag ? slid_days(bars, drag, filtered) : filtered;
  const slider = drag ?? slider_of(bars, filtered);
  const peak = Math.max(...bars.map(b => b.count));
  const release = handles => {
    setDrag(null);
    // a handle that went back where it was changes nothing
    if (String(handles) !== String(slider_of(bars, filtered))) onPick(stringify_days(slid_days(bars, handles, filtered)));
  };
  const inside = bar => !range || ((!range.to || bar.from <= range.to) && (!range.from || bar.to >= range.from));
  return <div className="qa-timeline-box">
    <div className="qa-timeline" role="group" aria-label={`Inputs ${words} each ${unit}`}>
      {bars.map(bar => {
        const value = stringify_days(bar);
        const label = `${unit === 'week' ? 'week of ' : ''}${describe_days(value)}: ${inputs_count(bar.count)}`;
        const picked = !!range && stringify_days(range) === value;
        return <button
          key={bar.from} type="button" className={inside(bar) ? 'qa-in-range' : undefined} disabled={!bar.count}
          aria-pressed={picked} aria-label={label} title={label}
          onClick={() => onPick(picked ? '' : value)}
        >
          <span style={{ height: bar.count ? `${Math.max(8, (100 * bar.count) / peak)}%` : 0 }}/>
        </button>;
      })}
    </div>
    {bars.length > 1 && <RangeSlider
      min={0} max={bars.length} stepSize={1} labelRenderer={false}
      value={slider}
      onChange={setDrag}
      onRelease={release}
      handleHtmlProps={{
        start: { 'aria-label': `Start of the days ${words}`, 'aria-valuetext': range?.from ? describe_days(range.from) : 'no limit' },
        end: { 'aria-label': `End of the days ${words}`, 'aria-valuetext': range?.to ? describe_days(range.to) : 'no limit' },
      }}
    />}
    <div className={`qa-timeline-ends ${Classes.TEXT_MUTED}`} aria-hidden>
      {drag
        ? <span>{describe_days(stringify_days(range)) || 'All days'}</span>
        : <>
          <span>{describe_days(days[0][0])}</span>
          {days.length > 1 && <span>{describe_days(days[days.length - 1][0])}</span>}
        </>}
    </div>
  </div>;
};

const RangePicker = ({ range, days, words, onPick }) => {
  // two months and the shortcuts don't fit in small windows
  const [narrow] = useState(() => !!window.matchMedia?.(narrow_window_query)?.matches);
  // while people pick: one end only. It's a filter once they picked the other, or closed the calendar
  const [draft, setDraft] = useState(null);
  const shown = draft ?? [from_day(range?.from), from_day(range?.to)];
  const send = ([from, to]) => {
    setDraft(null);
    onPick(stringify_days({ from: to_day(from), to: to_day(to) }));
  };
  const known = [range?.from, range?.to, days[0]?.[0], days[days.length - 1]?.[0]].filter(Boolean);
  const now = today();
  // the years the calendar offers: those of the inputs, and the last few for the shortcuts
  const first_year = Math.min(...[now, ...known].map(day => Number(day.slice(0, 4)))) - 2;
  const last_day = [now, ...known].sort().at(-1);
  const props = [
    { small: true, placeholder: 'From', 'aria-label': `First day ${words}` },
    { small: true, placeholder: 'To', 'aria-label': `Last day ${words}` },
  ];
  return <div className="qa-dates-range">
    <Suspense fallback={<ControlGroup>{props.map(p => <InputGroup key={p.placeholder} {...p} disabled/>)}</ControlGroup>}>
      <DateRangeInput
        value={shown}
        minDate={new Date(first_year, 0, 1)}
        maxDate={from_day(last_day)}
        allowSingleDayRange
        singleMonthOnly={narrow}
        formatDate={date => format_local_date(date)}
        parseDate={text => parse_local_date(text)}
        onChange={next => next[0] && next[1] ? send(next) : next[0] || next[1] || !range ? setDraft(next) : send(next)}
        popoverProps={{ placement: narrow ? 'bottom-start' : 'right-start', onClosed: () => draft && send(draft) }}
        startInputProps={props[0]}
        endInputProps={props[1]}
        shortcuts={date_shortcuts().map(({ label, from, to }) => ({ label, dateRange: [from_day(from), from_day(to)] }))}
      />
    </Suspense>
    {range && <Button variant="minimal" size="small" icon="cross" aria-label={`Clear the days ${words}`} title="Clear" onClick={() => onPick('')}/>}
  </div>;
};

// `dates`: the server's counts (GET /inputs' `dates`), undefined on older servers: nothing to filter with
export const Dates = ({ dates, filters, setFilters }) => {
  const [chosen, setChosen] = useState(null);
  if (!dates) return null;
  const kind = chosen ?? default_kind(filters);
  const { words } = date_kinds.find(k => k.kind === kind);
  const { days = [], count = 0, unknown = 0, estimated } = dates[kind] ?? {};
  const estimates = describe_estimated(estimated);
  const range = parse_days(filters[kind]);
  const onPick = value => {
    // clearing doesn't move people to the other date
    setChosen(kind);
    setFilters({ [kind]: value });
  };
  const none = !dates.recorded?.count && !dates.modified?.count && !filters.recorded && !filters.modified;
  return <Section aria-label="Date">
    <div className="qa-dates-title">
      <h2 className={`qa-facet-title ${Classes.TEXT_MUTED}`}>Date</h2>
      {!none && <SegmentedControl
        size="small"
        aria-label="Which date"
        value={kind}
        onValueChange={setChosen}
        options={date_kinds.map(({ kind: value, label, title }) => ({ value, label, title }))}
      />}
    </div>
    {none
      ? <p className={`qa-facet-note ${Classes.TEXT_MUTED}`}>No dates yet: QA-Board reads them in the background, from the files on the server and the inputs’ metadata.</p>
      : <>
        <Timeline days={days} range={range} words={words} onPick={onPick}/>
        <RangePicker key={kind} range={range} days={days} words={words} onPick={onPick}/>
        {!!estimates && <p className={`qa-facet-note ${Classes.TEXT_MUTED}`} title="They don't say when they were recorded, in their metadata or EXIF: this is when their file was created, or their first run">{estimates}</p>}
        {unknown > 0 && <p className={`qa-facet-note ${Classes.TEXT_MUTED}`}>
          {count === 0 ? `No input here has a ${words} date` : `${inputs_count(unknown)} with no ${words} date${range ? ': left out' : ''}`}
        </p>}
      </>}
  </Section>;
};
