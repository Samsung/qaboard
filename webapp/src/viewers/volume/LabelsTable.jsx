import { Fragment } from "react";
import { Button } from "@blueprintjs/core";

import styles from "./labelsTable.module.css";
import { format_mean } from "./measures";
import { format_size, label_css, label_name } from "./slices";

const ROWS = 16;

const Dot = ({ color, square }) => <span style={{ display: 'inline-block', width: 10, height: 10, borderRadius: square ? 2 : 5, background: color, marginRight: 6, flex: 'none' }}/>;

// What each label takes and measures, under the slices.
// maps: [{ key, name, css, map: a label map with its label_stats, measures: { label: { mean, std, dice } } while they're
// computed: undefined, has_values: on the image's grid, has_dice: on the ground truth's }]
// unit: of the voxels' sizes, when the project says it, else the files'
export const LabelsTable = ({ maps, names, unit, onSelect }) => {
  const rows = new Map();
  for (const { key, map } of maps)
    for (const entry of map.labels) {
      if (!rows.has(entry.label)) rows.set(entry.label, {});
      rows.get(entry.label)[key] = entry;
    }
  const labels = [...rows.keys()].sort((a, b) => a - b);
  if (labels.length === 0) return null;

  const with_values = maps.filter(({ has_values }) => has_values);
  const with_dice = maps.filter(({ has_dice }) => has_dice);
  const groups = [
    { title: 'Volume', of: maps, cell: ({ key, map }, label) => (rows.get(label)[key] ? format_size(rows.get(label)[key].count, unit ? { ...map, unit } : map) : <span className="bp6-text-muted">none</span>) },
    { title: 'Mean ± SD', of: with_values, cell: ({ measures }, label) => (measures ? format_mean(measures[label]) : '…') },
    { title: 'Dice', of: with_dice, cell: ({ measures }, label) => (measures ? measures[label]?.dice?.toFixed(3) : '…') },
  ].filter(({ of }) => of.length > 0);

  return <div className="volume-labels">
    <div className={styles.scroller}>
      <table className={styles.table}>
        <thead>
          <tr>
            <th className={styles.label} scope="col" rowSpan={2}>Label</th>
            {groups.map(({ title, of }) => <th key={title} className={`${styles.group} ${styles.first}`} scope="colgroup" colSpan={of.length}>{title}</th>)}
          </tr>
          <tr>
            {groups.map(({ title, of }) => <Fragment key={title}>
              {of.map(({ key, name, css }, i) => <th key={key} className={i === 0 ? styles.first : undefined} scope="col"><Dot color={css}/>{name}</th>)}
            </Fragment>)}
          </tr>
        </thead>
        <tbody>
          {labels.slice(0, ROWS).map(label => {
            const name = label_name(names, label);
            const found = maps.filter(({ key }) => rows.get(label)[key]);
            return <tr key={label} data-label={label}>
              <th className={styles.label} scope="row">
                <Button
                  size="small"
                  variant="minimal"
                  title={`Go to ${name === String(label) ? `label ${name}` : `${name} (label ${label})`}: ${found.map(({ key, name: map_name }) => `${rows.get(label)[key].count.toLocaleString('en')} voxels in ${map_name}`).join(', ')}`}
                  onClick={() => onSelect(rows.get(label)[found[0].key].center)}
                  style={{ fontSize: 12 }}
                >
                  <Dot square color={label_css(label)}/>
                  <strong>{name}</strong>
                </Button>
              </th>
              {groups.map(({ title, of, cell }) => <Fragment key={title}>
                {of.map((map, i) => <td key={map.key} className={i === 0 ? styles.first : undefined}>{cell(map, label)}</td>)}
              </Fragment>)}
            </tr>;
          })}
        </tbody>
      </table>
    </div>
    {(labels.length > ROWS || maps.some(({ map }) => map.more)) && <div className={`${styles.note} bp6-text-muted`}>
      {labels.length > ROWS ? `${(labels.length - ROWS).toLocaleString('en')} more labels` : 'and more labels'}
    </div>}
    {(with_values.length > 0 || with_dice.length > 0) && <p className={`${styles.note} bp6-text-muted`}>
      {with_values.length > 0 && <>Mean ± SD: the image's values inside the label, in the file's unit (Hounsfield units for CT scans). </>}
      {with_dice.length > 0 && <>Dice: how much a run's label overlaps the same label of the ground truth, from 0 (not at all) to 1 (the same voxels).</>}
    </p>}
  </div>;
};
