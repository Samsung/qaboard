// What people coming from other trackers ask about: where are the runs' ids, and how do I group runs? Two help
// popovers, next to what they explain: the table's Run column and the experiments' tree.
import { Button, Classes, PopoverNext } from "@blueprintjs/core";

import { Heading } from "../components/headings";
import { useSiteConfig } from "../hooks/server";

const Help = ({ label, title, children, anchor, page = 'log-from-code', width = 380 }) => {
  const { docs_root } = useSiteConfig();
  return <PopoverNext placement="bottom-start" content={<div style={{ padding: 12, maxWidth: width, fontSize: 13, lineHeight: 1.5 }}>
    <Heading look={5} style={{ marginBottom: 6 }}>{title}</Heading>
    {children}
    <a href={`${docs_root ?? '/'}docs/${page}#${anchor}`} target="_blank" rel="noopener noreferrer">Learn more</a>
  </div>}>
    <Button size="small" variant="minimal" icon="help" className={Classes.TEXT_MUTED} aria-label={label} style={{ minHeight: 18, minWidth: 18, padding: 1 }}/>
  </PopoverNext>;
};

export const RunNamesHelp = () => <Help label="How runs are named" title="Runs are named by what they ran" anchor="identity">
  <p>
    A run is its experiment, its input and its configuration: what you pass to <code>start_run()</code>. There is no
    random id to keep track of. Run the same configuration on another commit, and it is the same run: QA-Board
    compares the two.
  </p>
  <p>
    To start several runs of one configuration, give each its own seed:{" "}
    <code style={{ whiteSpace: 'nowrap' }}>{'configs=[{"lr": 1e-3, "seed": 1}]'}</code>. To point someone to a run, open it and copy its link.
  </p>
</Help>;

export const ExperimentsHelp = () => <Help label="How to group runs" title="Experiments nest with slashes" anchor="experiments">
  <p>
    <code style={{ whiteSpace: 'nowrap' }}>{'experiment="detector/lr-sweep/warmup"'}</code> files the run under <strong>detector</strong> ›{" "}
    <strong>lr-sweep</strong> › <strong>warmup</strong>. Each level lists and plots every run under it: there are no
    groups or tags to set up, a new name is a new group.
  </p>
</Help>;

const examples = [
  ['resnet lr=0.001', 'both words: anywhere in the input, configurations, parameters'],
  ['lr>0.001 seed=0', 'numbers are compared as numbers: = > >= < <='],
  ['-warmup', 'without the word'],
  ['adamw|sgd', 'one or the other (a regular expression)'],
  ['user:alice branch:main', 'who ran it, its branch'],
  ['experiment:detector commit:1f2e3d', 'its experiment, its commit'],
  ['status:failed', 'also success, missed'],
];

export const FilterHelp = () => <Help label="How to filter the runs" title="Filter the runs" page="user-guide/runs" anchor="filter" width={520}>
  <p>
    Every word must match. The filter looks at every run of the time window, not only at those loaded. It doesn&apos;t read
    metrics: click the title of a metric&apos;s column to sort the runs by it.
  </p>
  <table style={{ borderSpacing: '0 4px', marginBottom: 8 }}><tbody>
    {examples.map(([code, what]) => <tr key={code}>
      <td style={{ whiteSpace: 'nowrap', paddingRight: 10, verticalAlign: 'top' }}><code>{code}</code></td>
      <td>{what}</td>
    </tr>)}
  </tbody></table>
</Help>;
