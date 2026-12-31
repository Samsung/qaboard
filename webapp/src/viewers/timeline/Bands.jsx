// The regions over a waveform: a light tint of their color between their ends, that the pointer goes through but on the ends of
// the one selected
import { barBox, isTimed } from './intervals';
import { Marks } from './Marks';

// The props are the timeline's (Timeline.jsx). outline: without the tint, over a spectrogram
export const Bands = ({ what, drag, startDrag, shown, width, guide, outline = false }) => {
  const moved = region => drag?.id === region.id && drag.kind !== 'copy' ? { ...region, start: drag.start, end: drag.end }
    : drag?.also?.id === region.id ? { ...region, start: drag.also.start, end: drag.also.end } : region;
  const active = what.regions.find(region => region.id === what.selected_id);
  // a drawn one has the color of the next label
  const drawn = drag?.kind === 'draw' ? { id: 'drawn', color: what.drawing_label?.color, start: drag.start, end: drag.end }
    : drag?.kind === 'copy' ? { ...what.regions.find(region => region.id === drag.id), id: 'drawn', start: drag.start, end: drag.end } : null;
  const boxes = [...what.regions.filter(region => region !== active), active, drawn].filter(isTimed).flatMap(region => {
    const box = barBox(moved(region), shown, width, 2);
    return box ? [{ region, box }] : [];
  });
  const selected = active && what.canEdit(active) ? boxes.find(({ region }) => region === active) : null;
  return <>
    {boxes.map(({ region, box }) => <div
      key={region.id}
      className={['qa-timeline-region', outline && 'qa-timeline-region-outline', region.id === what.hovered && 'qa-timeline-region-hovered', (region === active || region === drawn) && 'qa-timeline-region-active'].filter(Boolean).join(' ')}
      style={{ left: box.left, width: box.width, '--qa-timeline-color': region.color ?? undefined }}
    />)}
    <Marks what={what} drag={drag} shown={shown} width={width} guide={guide}/>
    {selected && ['start', 'end'].filter(end => !selected.box[`${end}_cut`]).map(end => <span
      key={end} className="qa-timeline-region-end" data-handle={end} aria-hidden="true"
      // outside of a narrow one, for both to be there
      style={{ left: selected.box.left + (end === 'end' ? selected.box.width : 0) + (selected.box.width < 20 ? (end === 'end' ? 1 : -1) * (10 - selected.box.width / 2) : 0) }}
      onPointerDown={event => { event.stopPropagation(); startDrag(event, end, active); }}
    />)}
  </>;
};
