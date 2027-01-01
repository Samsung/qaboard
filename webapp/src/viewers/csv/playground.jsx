// The CSV viewer's table alone, with a generated list of detections: npm start, then open /csv-viewer.html
// ?rows=1000000 for a bigger one, ?single without a reference, ?all to show the rows that are the same, ?dark for the dark theme.
// ?new=<url>&ref=<url> for your own files (e.g. files in webapp/public/).
// It says how long reading and comparing took.
import { StrictMode, useEffect, useState } from 'react';
import { createRoot } from 'react-dom/client';
import { Classes } from '@blueprintjs/core';
import "normalize.css";
import "@blueprintjs/core/lib/css/blueprint.css";
import "../../App.css";

import { read_table } from './parse';
import { compare_tables, key_columns } from './compare';
import { CsvTable } from './CsvTable';

const params = new URLSearchParams(window.location.search);
const nb_rows = parseInt(params.get('rows') || '2000', 10);
if (params.has('dark')) document.documentElement.classList.add(Classes.DARK);

// deterministic noise in [0, 1)
const random = (i, salt) => ((((i + 1) * 2654435761) ^ (salt * 2246822519)) >>> 0) / 4294967296;
const detections = is_reference => {
  const lines = ['id,class,score,x (px),y (px),note'];
  for (let i = 0; i < nb_rows; i++) {
    if (i % 157 === (is_reference ? 7 : 11)) continue;
    const score = random(i, 1) * (!is_reference && i % 37 === 5 ? 0.8 : 1);
    lines.push(`d${i},${['car', 'person', 'truck'][i % 3]},${score.toFixed(3)},${(random(i, 2) * 1920).toFixed(1)},${(random(i, 3) * 1080).toFixed(1)},${i % 50 === 0 ? '"far, small"' : ''}`);
  }
  return lines.join('\n');
};

const Playground = () => {
  const [state, setState] = useState(null);
  useEffect(() => {
    const make = async () => {
      const own = ['new', 'ref'].filter(side => params.has(side)).map(side => fetch(params.get(side)).then(r => r.text()));
      const texts = own.length ? await Promise.all(own) : [detections(false), ...(params.has('single') ? [] : [detections(true)])];
      const start = performance.now();
      const [table, ref] = await Promise.all(texts.map(text => read_table(text)));
      const read = performance.now();
      const comparison = ref && await compare_tables(table, ref, { keys: key_columns(table, ref) });
      setState({ table, comparison, took: `read in ${Math.round(read - start)} ms, compared in ${Math.round(performance.now() - read)} ms` });
    };
    make();
  }, []);
  return <div style={{ padding: 16, background: 'var(--qa-background)', color: 'var(--qa-text)', minHeight: '100vh' }}>
    {state && <>
      <p>{state.took}</p>
      <CsvTable table={state.table} comparison={state.comparison} only_differences={!!state.comparison && !params.has('all')} height={600}/>
    </>}
  </div>;
};

createRoot(document.getElementById('root')).render(<StrictMode><Playground/></StrictMode>);
