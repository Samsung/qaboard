// Under the text of the values to try, when it is code (code.js): what it returns, or why it fails and where.
import { Button, Classes, Icon, Intent } from "@blueprintjs/core";

import { compact_json } from "./values";

const MAX_SHOWN_SETS = 20;
const plural = (n, word, words = `${word}s`) => `${n} ${n === 1 ? word : words}`;

/**
 * `model`: from model_from_text, `parameters`: model_to_parameters(model), `combinations`: count_combinations(model).
 * `onToTable`: replaces the code by what it returns, to edit it in the table.
 */
const CodeStatus = ({ model, parameters, combinations, onToTable }) => {
  if (model?.sets || !model) return null;
  if (model.pending) return <div className={`qa-code-status ${Classes.TEXT_MUTED}`} data-testid="tuning-code-running" role="status" style={{ margin: '6px 0' }}>
    Running the code…
  </div>;
  if (model.reason !== 'function') {
    if (!model.error) return null;
    return <div className="qa-code-status" data-testid="tuning-code-error" role="status" style={{ color: 'var(--qa-text-danger)', margin: '6px 0', display: 'flex', gap: 6, alignItems: 'baseline' }}>
      <Icon icon="error" size={12}/>
      <span className={Classes.MONOSPACE_TEXT} style={{ fontSize: 12, whiteSpace: 'pre-wrap' }}>
        {model.line ? `Line ${model.line}: ` : ''}{model.error}
      </span>
    </div>;
  }
  const sets = Array.isArray(parameters) ? parameters : [parameters ?? {}];
  return <div className="qa-code-status" data-testid="tuning-code-result" role="status" style={{ margin: '6px 0' }}>
    <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6, alignItems: 'center' }}>
      <Icon icon="tick-circle" intent={Intent.SUCCESS} size={12}/>
      <span>
        The code returns {sets.length > 1 ? `${plural(sets.length, 'parameter set')}, ` : ''}{plural(combinations ?? 0, 'combination')}.
      </span>
      {onToTable && <Button size="small" variant="minimal" intent={Intent.PRIMARY} icon="th" text="Edit the result in the table" onClick={onToTable}/>}
    </div>
    <details style={{ marginTop: 4 }}>
      <summary className={Classes.TEXT_MUTED} style={{ cursor: 'pointer', fontSize: 12 }}>What it returns</summary>
      <pre className={Classes.CODE_BLOCK} data-testid="tuning-code-preview" style={{ maxHeight: 200, overflow: 'auto', fontSize: 12, margin: '4px 0 0 0' }}>
        {sets.slice(0, MAX_SHOWN_SETS).map(set => compact_json(set)).join('\n')}
        {sets.length > MAX_SHOWN_SETS ? `\n… and ${sets.length - MAX_SHOWN_SETS} more` : ''}
      </pre>
    </details>
  </div>;
};

export default CodeStatus;
