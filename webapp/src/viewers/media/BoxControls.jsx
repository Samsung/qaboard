// What boxes to draw on a key's images: groups (predictions, ground truth...) on or off, a score threshold, and the
// legend: a color per label, the same on every image, each label shown or hidden by a click.
import { Button, Checkbox, Classes, Icon, Slider } from "@blueprintjs/core";

import { hiddenRegions, hiddenText } from "../../image-viewer/layers";
import { logged_layers, logged_key } from "../images/runLayers";
import { boxGroups, boxRegions, filterBoxes, has_label, labelColor, referenceFilters, validBoxes } from "./media";

// How many boxes the images show: { total, shown, uniform: the same number on every image that has boxes, each }.
// Counts are said once: "4 boxes each" in the controls when they're uniform, else on each image.
export const boxCounts = (items, filters, items_ref = []) => {
  const counted = (list, by) => list.map(item => [validBoxes(item).length, filterBoxes(validBoxes(item), by).length]);
  const per_image = [...counted(items, filters), ...counted(items_ref, referenceFilters(filters))].filter(([all]) => all > 0);
  const total = per_image.reduce((sum, [all]) => sum + all, 0);
  const shown = per_image.reduce((sum, [, n]) => sum + n, 0);
  const uniform = per_image.length > 0 && per_image.every(([, n]) => n === per_image[0][1]);
  return { total, shown, uniform, each: uniform ? per_image[0][1] : null, images: per_image.length };
};

const legend_style = { display: 'inline-flex', alignItems: 'center', gap: 3, border: 'none', background: 'none', padding: '0 2px', font: 'inherit', color: 'inherit', cursor: 'pointer', borderRadius: 2 };

// What people hid, in the image viewer's words: "Hidden: Boxes of main (12) · person (3)", and a click to show it. An image without
// boxes would read as "nothing found"
const Hidden = ({ items_new, items_ref, names, filters, onShow }) => {
  const [boxes, boxes_ref] = [items_new, items_ref ?? []].map(items => items.flatMap(boxRegions));
  const layers = logged_layers({ boxes, boxes_ref, names, merge: false }).map(layer => ({ ...layer, expected: true }));
  const keys = [false, true].flatMap(reference => [...(reference ? filters.hidden_ref : filters.hidden) ?? []].map(group => logged_key(group, reference)));
  const hidden = hiddenRegions(layers, layers.map(layer => layer.id).filter(id => !keys.includes(id)), { hiddenLabels: [...filters.hidden_labels ?? []], minScore: filters.min_score ?? 0 });
  if (hidden.length === 0) return null;
  return <span className="qa-media-hidden" role="status">
    <Icon icon="eye-off" size={12}/> Hidden: {hidden.map(hiddenText).join(' · ')}
    <Button size="small" variant="minimal" intent="warning" onClick={onShow}>Show</Button>
  </span>;
};

// items_new, items_ref: the images shown. filters: { hidden, hidden_ref: Sets of groups, hidden_labels: Set of labels, min_score }: what people
// chose for all the runs, in the image viewers too (images/runLayers.js). setFilters: of { hiddenLabels, minScore }. setGroup(group, shown)
const BoxControls = ({ items_new, items_ref = null, names, filters, setFilters, setGroup, showHidden, counts = boxCounts(items_new, filters, items_ref ?? []) }) => {
  const boxes = [...items_new, ...(items_ref ?? [])].flatMap(validBoxes);
  if (boxes.length === 0) return null;
  const groups = boxGroups(boxes);
  const labels = [...new Set(boxes.filter(has_label).map(box => String(box.label)))].sort();
  const scored = boxes.some(box => Number.isFinite(box.score));
  const hiddenLabels = [...filters.hidden_labels ?? []], minScore = filters.min_score ?? 0;
  const toggleLabel = label => setFilters({ minScore, hiddenLabels: hiddenLabels.includes(label) ? hiddenLabels.filter(l => l !== label) : [...hiddenLabels, label] });
  const is_hidden = group => !!filters.hidden?.has(group) && !!(filters.hidden_ref ?? filters.hidden).has(group);
  return <div style={{ display: 'flex', alignItems: 'center', flexWrap: 'wrap', gap: '2px 14px', fontSize: 11, margin: '2px 0 8px' }} data-testid="box-controls">
    {counts.uniform && <span className={Classes.TEXT_MUTED} data-testid="box-count">
      {counts.each} {counts.each === 1 ? 'box' : 'boxes'}{counts.images > 1 ? ' each' : ''}{counts.shown !== counts.total ? ` (of ${counts.total})` : ''}
    </span>}
    {(groups.length > 1 || groups.some(is_hidden)) && groups.map(group => <Checkbox key={group} inline checked={!is_hidden(group)} onChange={() => setGroup(group, is_hidden(group))} label={group || (groups.length > 1 ? 'no group' : 'Boxes')} style={{ margin: 0, fontSize: 11 }}/>)}
    {scored && <span style={{ display: 'inline-flex', alignItems: 'center', gap: 8 }}>
      score ≥ {minScore.toFixed(2)}
      <span className="qa-media-score" style={{ width: 90, display: 'inline-block', marginLeft: 4, marginRight: 8 }}>
        <Slider min={0} max={1} stepSize={0.05} labelRenderer={false} value={minScore} onChange={value => setFilters({ hiddenLabels, minScore: value })} handleHtmlProps={{ 'aria-label': 'Score threshold' }}/>
      </span>
    </span>}
    {labels.length > 0 && <span style={{ display: 'inline-flex', flexWrap: 'wrap', gap: '0 6px' }} role="group" aria-label="Labels">
      {labels.slice(0, 16).map(label => {
        const hidden = !!filters.hidden_labels?.has(label);
        return <button key={label} type="button" className="qa-media-legend" aria-pressed={!hidden} title={hidden ? `Show the ${label} boxes` : `Hide the ${label} boxes`} onClick={() => toggleLabel(label)} style={{ ...legend_style, opacity: hidden ? 0.45 : 1, textDecoration: hidden ? 'line-through' : undefined }}>
          <span aria-hidden style={{ width: 9, height: 9, border: `2px solid ${labelColor(label)}`, background: hidden ? undefined : `${labelColor(label)}55`, borderRadius: 1 }}/>{label}
        </button>;
      })}
      {labels.length > 16 && <span className={Classes.TEXT_MUTED}>+{labels.length - 16}</span>}
    </span>}
    <Hidden items_new={items_new} items_ref={items_ref} names={names} filters={filters} onShow={showHidden}/>
  </div>;
};

export default BoxControls;
