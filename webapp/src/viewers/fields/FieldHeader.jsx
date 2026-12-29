// Above a field: which variable and step, the color bars, the statistics of the difference, the values under the pointer.
// In the image viewer's header (its `numeric.renderHeader`), so that it stays in full screen.
import { useEffect, useState, useSyncExternalStore } from "react";
import { Button, HTMLSelect, Slider } from "@blueprintjs/core";

import { useImageValue } from "../../image-viewer/panels";
import { LevelInput } from "../LevelInput";
import { COLORMAPS, DIVERGING, gradient_of } from "./colors";
import { file_index, format_signed, format_step, format_tick, format_value, position_at, with_unit } from "./grid";
import { MISSING, ONLY_FIRST_COLOR, ONLY_SECOND_COLOR } from "./plane";
import styles from "./fields.module.css";

const rgb = color => `rgb(${color.join(', ')})`;
const count = (n, what) => `${n.toLocaleString('en')} ${what}`;

const Swatch = ({ color, checkered }) => <span
  className={styles.swatch}
  style={{ background: checkered ? `repeating-conic-gradient(${rgb(MISSING[0])} 0 25%, ${rgb(MISSING[1])} 0 50%) 0 0 / 6px 6px` : rgb(color) }}
/>;

// The colors, with the values they stand for. below, above: the lowest and highest values, when they're out of the bar
const ColorBar = ({ label, colormap, low, high, unit, below, above, onLow, onHigh, children }) => <div className={styles.bar} role="group" aria-label={label}>
  <span className={styles.name}>{label}</span>
  <LevelInput label={`${label}: value of the first color`} value={low} onChange={onLow} format={format_value} width={76}/>
  <span className={styles.gradient}>
    <span className={styles.colors} style={{ background: gradient_of(colormap) }}>
      {below !== null && <span className={styles.below} title={`Lower values have the first color, down to ${format_value(below)}`}>◂</span>}
      {above !== null && <span className={styles.above} title={`Higher values have the last color, up to ${format_value(above)}`}>▸</span>}
    </span>
    <span className={styles.ticks}>{[0.25, 0.5, 0.75].map(t => <span key={t} style={{ left: `${100 * t}%` }}>{format_tick(low + t * (high - low), high - low)}</span>)}</span>
  </span>
  <LevelInput label={`${label}: value of the last color`} value={high} onChange={onHigh} format={format_value} width={76}/>
  {unit && <span>{unit}</span>}
  {children}
</div>;

// The value and the position under the pointer, on each side
const Readout = ({ controller, tiles, images, sizes, order, names, comparing, planes, unit, refused }) => {
  // It reads the image viewer as it renders: nothing to memoize
  'use no memo';
  const pointer = useSyncExternalStore(controller.subscribePointer, controller.getPointer);
  // zooming moves what's under the pointer
  const [, redraw] = useState(0);
  useEffect(() => controller.onDraw(() => redraw(n => n + 1)), [controller]);
  const [last, setLast] = useState(null);
  // also from the other viewers of the same input
  const hovering = pointer?.point ?? null;
  if (hovering && hovering !== last) setLast(hovering);
  const point = hovering ?? last;
  const pixel = { a: point ? controller.imagePixel('a', point) : null, b: point && comparing ? controller.imagePixel('b', point) : null };
  const read = {
    a: useImageValue(tiles, images.a, sizes.a, pixel.a),
    b: useImageValue(tiles, comparing ? images.b : null, sizes.b, pixel.b),
  };
  const value = name => read[name]?.value?.[0];
  const [first, second] = order;
  const where = pixel[first] ? first : second;
  if (!pixel.a && !pixel.b) return <div className={`${styles.readout} ${styles.muted}`}>Point at a value to read it</div>;
  const [column, row] = file_index(planes[where], pixel[where].x, pixel[where].y);
  const same_place = pixel.a && pixel.b && pixel.a.x === pixel.b.x && pixel.a.y === pixel.b.y;
  const side = name => <span key={name} data-side={name}>
    <span style={{ color: `var(--qiv-${name}, ${name === 'a' ? 'var(--qiv-primary)' : 'var(--qiv-reference)'})` }}>{names[name]}</span>{' '}
    {read[name]?.error ?? (value(name) === undefined ? '…' : value(name) !== value(name) ? 'missing' : with_unit(format_value(value(name), 7), unit))}
  </span>;
  const [v, w] = [value(first), value(second)];
  const both = Number.isFinite(v) && Number.isFinite(w);
  return <div className={`${styles.readout} ${hovering ? '' : styles.stale}`}>
    {pointer?.pinned && <Button size="small" variant="minimal" icon="pin" text="Pinned" title="Follow the pointer again (Esc)" onClick={() => controller.unpin()}/>}
    <span className={styles.muted}>column {column} row {row}</span>
    {position_at(planes[where].grid, pixel[where].x, pixel[where].y).map(({ name, text }) => <span key={name} className={styles.muted}>{name} {text}</span>)}
    {comparing && !same_place && pixel[second] && pixel[first] && <span className={styles.muted}>({names[second]}: column {file_index(planes[second], pixel[second].x, pixel[second].y).join(' row ')})</span>}
    {(comparing ? order : ['a']).map(side)}
    {comparing && !refused && same_place && v !== undefined && w !== undefined && <span data-side="difference" title={`${names[first]} − ${names[second]}`}>
      <strong>Δ</strong> {both ? with_unit(format_signed(v - w, 5), unit) : 'none'}
    </span>}
  </div>;
};

// How far apart they are: the numbers people report
const Difference = ({ controller, stats, plane, names, order, unit, onlyColors }) => {
  // the engine subtracts b from a: swapped, the signs change
  const sign = order[0] === 'a' ? 1 : -1;
  const one_side = [[stats.only_first, 'a', ONLY_FIRST_COLOR], [stats.only_second, 'b', ONLY_SECOND_COLOR]].filter(([n]) => n > 0);
  // null when nothing differs
  const [x, y] = stats.at ?? [0, 0];
  const show = () => {
    controller.fitRegion({ x: x - 20, y: y - 20, w: 41, h: 41 });
  };
  return <div className={styles.summary} data-testid="field-difference">
    <span className={styles.name}>{names[order[0]]} − {names[order[1]]}</span>
    {!stats.count ? <span>no place where both have a value</span>
      : !stats.differ ? <span>the same values</span>
      : <>
        <span>
          largest <strong>{with_unit(format_signed(sign * stats.largest), unit)}</strong>
          {' '}<Button size="small" variant="minimal" className={styles.at} text={`at column ${file_index(plane, x, y).join(' row ')}`} title="Zoom in on the largest difference" onClick={show}/>
        </span>
        <span>mean <strong>{with_unit(format_signed(sign * stats.mean), unit)}</strong></span>
        <span>RMS <strong>{with_unit(format_value(stats.rms), unit)}</strong></span>
      </>}
    {one_side.map(([n, name, color]) => <span key={name} title="Left out of the difference and its statistics">
      {onlyColors && <Swatch color={color}/>}{count(n, `only in ${names[name]}`)}
    </span>)}
  </div>;
};

export const FieldHeader = ({
  controller, tiles, images, sizes, names, order, comparing, mode, neutral,
  variables, variable, at, onVariable, onStep, planes, difference, window, onWindow, is_auto, colormap, onColormap, reach, onReach, is_auto_reach, notes, unit: given_unit,
}) => {
  // the project's names the values, it doesn't convert them
  const unit = given_unit ?? planes.a.unit ?? planes.b?.unit;
  const all = [planes.a.stats, planes.b?.stats].filter(stats => stats?.count);
  const min = all.length ? Math.min(...all.map(stats => stats.min)) : null;
  const max = all.length ? Math.max(...all.map(stats => stats.max)) : null;
  const [low, high] = window;
  const is_full = low === min && high === max;
  const sides = comparing ? ['a', 'b'] : ['a'];
  const refused = difference?.refused;
  const largest = Math.abs(difference?.stats?.largest ?? 0);
  return <div className={styles.header}>
    {(variables.length > 1 || variable.steps.length > 0) && <div className={styles.row}>
      {variables.length > 1 && <label className={styles.control}>
        <span className={styles.name}>Variable</span>
        <HTMLSelect
          minimal
          aria-label="Variable"
          className={styles.variables}
          value={variable.name}
          onChange={event => onVariable(event.target.value)}
          options={variables.map(({ name, label }) => ({ value: name, label: label ? `${name}: ${label}` : name }))}
        />
      </label>}
      {variable.steps.map((step, i) => <label key={step.name} className={styles.control}>
        <span className={styles.name}>{step.name}</span>
        <span className={styles.slider}>
          <Slider
            min={0} max={Math.max(1, step.size - 1)} stepSize={1} labelRenderer={false} disabled={step.size < 2}
            value={at[i]}
            onChange={value => onStep(i, value)}
            handleHtmlProps={{ 'aria-label': step.name }}
          />
        </span>
        <span className={styles.step}>{format_step({ value: step.values?.[at[i]], unit: step.unit, calendar: step.calendar, index: at[i] })}{step.labels?.[at[i]] ? ` ${step.labels[at[i]]}` : step.values ? '' : ` of ${step.size - 1}`}</span>
      </label>)}
    </div>}
    <div className={styles.row}>
      <ColorBar
        label="Values"
        colormap={colormap}
        low={low}
        high={high}
        unit={unit}
        below={min !== null && min < low ? min : null}
        above={max !== null && max > high ? max : null}
        onLow={value => onWindow([Math.min(value, high), Math.max(value, high)])}
        onHigh={value => onWindow([Math.min(low, value), Math.max(low, value)])}
      >
        {!is_auto && <Button size="small" variant="minimal" text="Auto" title="The colors chosen from the values again" onClick={() => onWindow(null)}/>}
        {!is_full && min !== null && <Button size="small" variant="minimal" text="Full range" title={`From the lowest value to the highest: ${format_value(min)} to ${format_value(max)}`} onClick={() => onWindow([min, max])}/>}
        <HTMLSelect minimal aria-label="Colormap" value={colormap} onChange={event => onColormap(event.target.value)} options={Object.entries(COLORMAPS).map(([value, label]) => ({ value, label }))}/>
      </ColorBar>
      {mode === 'difference' && comparing && !refused && <ColorBar
        label="Difference"
        colormap={DIVERGING}
        low={-reach}
        high={reach}
        unit={unit}
        below={largest > reach ? -largest : null}
        above={largest > reach ? largest : null}
        onLow={value => value && onReach(Math.abs(value))}
        onHigh={value => value && onReach(Math.abs(value))}
      >
        {!is_auto_reach && <Button size="small" variant="minimal" text="Auto" title="Up to the largest difference again" onClick={() => onReach(null)}/>}
      </ColorBar>}
      {sides.map(name => {
        const { missing, infinite } = planes[name].stats;
        return (missing > 0 || infinite > 0) && <span key={name} className={styles.missing} title="Left out of the colors' range and of the statistics">
          {missing > 0 && <><Swatch checkered/>{count(missing, `missing${comparing ? ` in ${names[name]}` : ''}`)}</>}
          {infinite > 0 && <>{missing > 0 ? ', ' : ''}{count(infinite, `infinite${comparing ? ` in ${names[name]}` : ''}`)}</>}
        </span>;
      })}
    </div>
    {comparing && !neutral && (refused
      ? <div className={styles.summary} data-testid="field-difference"><span className={styles.warning}>Not subtracted. {refused}.</span></div>
      : difference && <Difference plane={planes.a} controller={controller} stats={difference.stats} names={names} order={order} unit={unit} onlyColors={mode === 'difference'}/>)}
    {notes.map(note => <div key={note} className={styles.warning}>{note}</div>)}
    <Readout controller={controller} tiles={tiles} images={images} sizes={sizes} order={order} names={names} comparing={comparing} planes={planes} unit={unit} refused={refused}/>
  </div>;
};
