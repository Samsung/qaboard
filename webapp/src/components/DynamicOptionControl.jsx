import { HTMLSelect, Slider } from '@blueprintjs/core';

import { runs_of_changes } from '../utils/optionChanges';
import styles from './DynamicOptionControl.module.css';

const no_changes = {};

// Under the slider's steps: a dot for each value, or a bar for several in a row, hollow when the files are the reference's
const Marks = ({ option, changes }) => <div className={styles.marks}>
  {runs_of_changes(option, changes).map(({ state, from, to }) => {
    const span = option.max - option.min;
    return <span
      key={from}
      className={styles[state]}
      style={{ left: `${100 * (from - option.min) / span}%`, width: `calc(${100 * (to - from) / span}% + 8px)` }}
      title={`${from === to ? from : `${from} to ${to}`}: ${state === 'same' ? 'identical to the reference' : 'differs from the reference'}`}
    />;
  })}
</div>;

// The input of a dynamic option: a slider over consecutive numbers (e.g. frames), else a select.
// Without selectedValue but with a defaultLabel (e.g. "Each run's last"), it says that each run shows its own default:
// the select gets it as its first entry, the slider's handle sits at the end the default is at.
// Choosing that entry calls onChange(undefined).
// changes: { [value]: 'same' | 'different' }, how each value's files compare with the reference's (utils/optionChanges.js)
const DynamicOptionControl = ({
  name,
  label = name,
  option,
  selectedValue,
  defaultLabel,
  defaultRule = 'first',
  onChange,
  disabled = false,
  showLabel = false,
  changes = no_changes,
  style = {}
}) => {
  if (!option.values || option.values.length === 0) {
    return null;
  }

  const unset = (selectedValue === undefined || selectedValue === null) && !!defaultLabel;
  const valueToUse = selectedValue || option.values[0];

  const handleChange = (value) => {
    if (typeof onChange === 'function') {
      onChange(value);
    }
  };

  const label_element = showLabel && (
    <div style={{ fontSize: '12px', color: 'var(--qa-text-muted)', marginBottom: '4px' }}>
      {label}
    </div>
  );

  if (option.type === 'slider') {
    const marked = Object.keys(changes).length > 0;
    const value = unset ? (defaultRule === 'last' ? option.max : option.min) : parseFloat(valueToUse);
    return (
      // the handle shows the value: the ends are enough as labels.
      // Blueprint's slider overflows its box by half a handle on each side
      <div className={marked ? styles.marked : undefined} style={{ padding: '0 8px', ...style }}>
        {label_element}
        <Slider
          value={value}
          min={option.min}
          max={option.max}
          onChange={(value) => {
            const rawValue = option.toRaw?.[value] || value;
            handleChange(rawValue);
          }}
          labelValues={[option.min, option.max]}
          labelRenderer={(value, opts) => opts?.isHandleTooltip && unset ? (defaultRule === 'last' ? 'Last' : 'First') : value}
          showTrackFill={!unset}
          disabled={disabled}
          handleHtmlProps={{ 'aria-label': label, 'aria-valuetext': unset ? defaultLabel : changes[valueToUse] ? `${value}, ${changes[valueToUse] === 'same' ? 'identical to the reference' : 'differs from the reference'}` : undefined }}
        />
        {marked && <Marks option={option} changes={changes}/>}
      </div>
    );
  } else {
    return (
      <div style={style}>
        {label_element}
        <HTMLSelect
          value={unset ? '' : valueToUse}
          onChange={(e) => handleChange(e.target.value === '' ? undefined : e.target.value)}
          disabled={disabled || option.values.length === 1}
          fill
          aria-label={label}
        >
          {defaultLabel && <option value="">{defaultLabel} (default)</option>}
          {option.values.map(value => (
            <option key={value} value={value}>{value}{changes[value] === 'different' ? ' (differs)' : ''}</option>
          ))}
        </HTMLSelect>
      </div>
    );
  }
};

export default DynamicOptionControl;
