// The metrics of a rule: a name, several, or patterns, comma-separated. It suggests the metrics of the project's latest results
// for the name being typed; anything else can be typed too, runs may return it later.
import { useId, useRef, useState } from "react";
import { InputGroup } from "@blueprintjs/core";

import { complete_name, typed_name, typed_names } from "./rules";
import { direction_text, suggested_metrics } from "./quality";
import styles from "./RuleEditor.module.css";

const max_suggestions = 50;

// known: known_metrics(), null while they load. row: the editor's. onDone: a metric was picked, or people went elsewhere
export const MetricInput = ({ row, known, onChange, onDone, className, ...props }) => {
  const id = useId();
  const input = useRef(null);
  // 'typing': what matches what's typed. 'all': asked with a click or ↓, a name that's there doesn't filter the others out
  const [open, setOpen] = useState(null);
  const [active, setActive] = useState(null);
  const [caret, setCaret] = useState(0);

  const listed = typed_names(row, 'metric');
  const typed = typed_name(row.metric, caret);
  const query = open === 'all' && known?.by_name.get(typed)?.measured ? '' : typed;
  const options = open && known ? suggested_metrics(known, query, listed).slice(0, max_suggestions) : [];
  const is_open = options.length > 0;
  const current = is_open ? options.findIndex(option => option.metric === active) : -1;

  const show = how => { setCaret(input.current?.selectionStart ?? row.metric.length); setOpen(how); setActive(null); };
  const close = () => { setOpen(null); setActive(null); };
  const choose = metric => {
    const { text, caret: end } = complete_name(row.metric, caret, metric);
    onChange(text);
    onDone();
    close();
    // once the field has its new text
    requestAnimationFrame(() => input.current?.setSelectionRange(end, end));
  };
  const activate = to => {
    const index = (to + options.length) % options.length;
    setActive(options[index].metric);
    document.getElementById(`${id}-${index}`)?.scrollIntoView?.({ block: 'nearest' });
  };
  const onKeyDown = e => {
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault();
      if (!is_open) show('all');
      else if (e.key === 'ArrowDown') activate(current + 1);
      else activate(current < 0 ? options.length - 1 : current - 1);
    } else if (e.key === 'Enter' && current >= 0) {
      // not the form's
      e.preventDefault();
      choose(options[current].metric);
    } else if (e.key === 'Escape' && is_open) {
      e.preventDefault();
      e.stopPropagation();
      close();
    }
  };

  return <div className={`${styles.combobox} ${className ?? ''}`}>
    <InputGroup
      {...props}
      inputRef={input}
      role="combobox"
      aria-label="Metric"
      aria-autocomplete="list"
      aria-expanded={is_open}
      aria-controls={is_open ? `${id}-list` : undefined}
      aria-activedescendant={current >= 0 ? `${id}-${current}` : undefined}
      autoComplete="off"
      autoCapitalize="off"
      spellCheck={false}
      placeholder="metric, e.g. psnr"
      value={row.metric}
      onChange={e => { onChange(e.target.value); show('typing'); }}
      onKeyDown={onKeyDown}
      onClick={() => show('all')}
      onBlur={() => { close(); onDone(); }}
    />
    {/* oxlint-disable-next-line jsx-a11y/no-static-element-interactions -- clicks in the list keep the focus in the field */}
    {is_open && <div className={styles.suggestions} onMouseDown={e => e.preventDefault()}>
      <div id={`${id}-list`} role="listbox" aria-label="Suggestions">
        {options.map(({ metric, info, direction, measured }, index) => {
          const details = [
            info.label !== metric && info.label,
            measured.kind === 'check' ? 'pass or fail' : info.suffix?.trim(),
            measured.kind === 'number' && direction !== null && `${direction_text(direction)} is better`,
          ].filter(Boolean).join(' · ');
          // the field keeps the focus: the keyboard moves through the options from there (aria-activedescendant)
          // oxlint-disable-next-line jsx-a11y/click-events-have-key-events
          return <div
            key={metric}
            id={`${id}-${index}`}
            role="option"
            tabIndex={-1}
            aria-selected={metric === active}
            onMouseMove={() => { if (active !== metric) setActive(metric); }}
            onClick={() => choose(metric)}
          >
            <code>{metric}</code>
            {details && <span>{details}</span>}
          </div>;
        })}
      </div>
    </div>}
  </div>;
};
