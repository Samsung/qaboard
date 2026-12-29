// One sample across every step it was logged at, as a filmstrip: the new run's above, the reference's below (its own
// nearest earlier step, labeled when it isn't the same). The header names the two rows once. Clicking a frame selects
// its step.
import { useEffect, useRef } from "react";
import { useVirtualizer } from "@tanstack/react-virtual";
import { Button, Classes } from "@blueprintjs/core";

import { STEP_CURSOR_COLOR } from "../../design/sideColors";
import { useMediaContext } from "./context";
import { STICKY_MARGIN, useScrollIntoView } from "./scroll";
import { Thumbnail, slotSize } from "./ImageGrid";
import { referenceFilters, evolution, formatStep, itemAt, matchItem } from "./media";

const SIZE = 104;
const GAP = 6;

const EvolutionStrip = ({ name, sample, model_new, model_ref, output_new, output_ref, step, onStep, onClose, names, colors, filters, annotations_on, onShowHidden }) => {
  const { fileUrl } = useMediaContext();
  const scroll = useRef(null);
  const frames = evolution(model_new, name, sample).filter(frame => frame.item);
  const first = frames[0]?.item;
  const root = useScrollIntoView(sample);
  const slot = slotSize(first, null, SIZE);
  // oxlint-disable-next-line react/incompatible-library -- the compiler doesn't memoize this component: fine, it renders the frames in view
  const virtualizer = useVirtualizer({
    horizontal: true,
    count: frames.length,
    getScrollElement: () => scroll.current,
    estimateSize: () => SIZE + GAP,
    overscan: 6,
    initialRect: { width: 800, height: 300 },
  });
  const selected = frames.findIndex(frame => frame.step === step);
  useEffect(() => {
    if (selected >= 0) virtualizer.scrollToIndex(selected, { align: 'center' });
  }, [selected, virtualizer]);
  const label = first?.caption ?? first?.id ?? sample;
  const row_height = 18 + slot.height + (model_ref ? slot.height + 20 : 0) + 4;
  return <div ref={root} data-testid="evolution-strip" style={{ scrollMarginTop: STICKY_MARGIN, border: '1px solid rgba(128, 128, 128, 0.25)', borderRadius: 3, padding: '4px 6px 6px', margin: '4px 0 10px' }}>
    <div style={{ display: 'flex', alignItems: 'center', gap: 6, fontSize: 12, marginBottom: 4 }}>
      <strong>{label}</strong>
      <span className={Classes.TEXT_MUTED}>across {frames.length} steps</span>
      {model_ref && <span className={Classes.TEXT_MUTED} data-testid="evolution-rows">
        · <strong>{names.new}</strong> above, <span aria-hidden style={{ display: 'inline-block', width: 9, height: 9, border: `2px solid ${colors.reference}`, verticalAlign: 'middle', marginRight: 3 }}/><strong>{names.reference}</strong> below
      </span>}
      <span style={{ flex: 1 }}/>
      <Button size="small" variant="minimal" icon="cross" aria-label="Close the evolution strip" onClick={onClose}/>
    </div>
    {frames.length === 0 ? <span className={Classes.TEXT_MUTED}>This sample isn't in the run.</span>
      : <div ref={scroll} style={{ overflowX: 'auto', overflowY: 'hidden', height: row_height + 14 }}>
        <div style={{ width: virtualizer.getTotalSize(), height: row_height, position: 'relative' }}>
          {virtualizer.getVirtualItems().map(virtual => {
            const { step: frame_step, item } = frames[virtual.index];
            const at_ref = model_ref ? itemAt(model_ref, name, frame_step) : null;
            // the n-th "cat" of the step with the reference's n-th
            const ref = at_ref ? matchItem(item, at_ref.items, model_new.keys[name].by_step.get(frame_step)).item : null;
            const is_selected = frame_step === step;
            return <div key={virtual.key} style={{ position: 'absolute', left: 0, top: 0, width: SIZE, transform: `translateX(${virtual.start}px)`, display: 'flex', flexDirection: 'column', gap: 2 }}>
              <span style={{ fontSize: 10, fontWeight: is_selected ? 700 : 400, color: is_selected ? STEP_CURSOR_COLOR : undefined, height: 16 }}>{formatStep(frame_step)}</span>
              <Thumbnail src={fileUrl(output_new, item.path)} item={item} size={SIZE} selected={is_selected} filters={filters} annotations={annotations_on?.(output_new)} onShowHidden={onShowHidden} onClick={() => onStep(frame_step)} title={`${names.new}, step ${frame_step}`}/>
              {model_ref && (ref
                ? <>
                  <Thumbnail src={fileUrl(output_ref, ref.path)} item={ref} size={SIZE} color={colors.reference} filters={referenceFilters(filters)} annotations={annotations_on?.(output_ref)} onShowHidden={onShowHidden} onClick={() => onStep(frame_step)} title={`${names.reference}, step ${at_ref.step}`}/>
                  {/* the reference's row is named in the header: here only its step, when it isn't this one */}
                  <span className={Classes.TEXT_MUTED} style={{ fontSize: 10, height: 16 }} title={at_ref.step !== frame_step ? `${names.reference}'s last before ${formatStep(frame_step)}` : undefined}>{at_ref.step !== frame_step ? `@ ${formatStep(at_ref.step)}` : ''}</span>
                </>
                : <div className={Classes.TEXT_MUTED} style={{ height: slot.height + 18, fontSize: 10, display: 'flex', alignItems: 'center', justifyContent: 'center', border: '1px dashed rgba(128,128,128,0.35)' }}>—</div>)}
            </div>;
          })}
        </div>
      </div>}
  </div>;
};

export default EvolutionStrip;
