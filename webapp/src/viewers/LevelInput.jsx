import { useState } from "react";
import { InputGroup } from "@blueprintjs/core";

// A bound of the values drawn, typed by people: applied on Enter or when they leave the field
export const LevelInput = ({ value, onChange, label, format, width = 64 }) => {
  const [text, setText] = useState(null);
  const commit = () => {
    if (text === null) return;
    const number = parseFloat(text.replace('−', '-'));
    if (Number.isFinite(number)) onChange(number);
    setText(null);
  };
  return <InputGroup
    size="small"
    aria-label={label}
    value={text ?? format(value)}
    onChange={event => setText(event.target.value)}
    onBlur={commit}
    onKeyDown={event => event.key === 'Enter' && commit()}
    style={{ width, textAlign: 'center' }}
  />;
};
