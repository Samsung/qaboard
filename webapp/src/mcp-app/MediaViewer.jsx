// What a run logged at its steps besides numbers (images, sounds, tables, histograms, texts...), by step, next to the
// reference's: media.jsonl says what there is, each file is asked for when it shows
import { useMemo, useState } from "react";
import { Icon } from "@blueprintjs/core";

import { boxGroups, boxInPixels, boxLabel, groupKeys, itemAt, labelColor, mediaSteps, nextStep, parseMedia, snap, summary, validBoxes } from "../viewers/media/media";
import { useTool } from "./useTool";
import { finite, list, strings, text } from "./format";
import { tick } from "./scale";
import { Button, Empty, Loading, Search } from "./ui";

const PAGE = 12;

// Small images as the server makes them, the same tool as the runs' contact sheet
export function useThumbnail(run_id, path, size = 480) {
  const { result, error, loading } = useTool("thumbnails", run_id && path ? { run_ids: [run_id], path, size } : null);
  const image = list(result?.structuredContent?.images)[0];
  return { src: /^data:image\/(png|jpeg|webp|gif);base64,/.test(image?.image) ? image.image : null, error: error?.message ?? image?.error, loading };
}

function Boxes({ item }) {
  const boxes = validBoxes(item).slice(0, 200);
  if (!boxes.length || !finite(item.width) || !finite(item.height)) return null;
  const line = Math.max(item.width, item.height) / 240;
  return <svg className="qa-boxes" viewBox={`0 0 ${item.width} ${item.height}`} preserveAspectRatio="none" aria-hidden="true">
    {boxes.map((box, i) => { const { x, y, w, h } = boxInPixels(box, item.width, item.height); return <rect key={i} x={x} y={y} width={w} height={h} fill="none" stroke={labelColor(box.label)} strokeWidth={line}><title>{text(boxLabel(box))}</title></rect>; })}
  </svg>;
}

function MediaImage({ run_id, item, name }) {
  const { src, error, loading } = useThumbnail(run_id, text(item.path));
  if (error) return <div className="qa-thumb-empty">{text(error)}</div>;
  if (loading || !src) return <div className="qa-thumb-empty"><span className="qa-spinner"/></div>;
  return <span className="qa-media-image"><img src={src} alt={`${name}: ${text(item.caption) || text(item.key)}`}/><Boxes item={item}/></span>;
}

function Histogram({ item }) {
  const bins = Array.isArray(item.bins) ? item.bins : [], counts = Array.isArray(item.counts) ? item.counts.map(v => finite(v) ? v : 0) : [];
  const max = Math.max(...counts);
  if (!(max > 0) || bins.length !== counts.length + 1) return <div className="qa-thumb-empty">No values</div>;
  return <svg className="qa-histogram" viewBox="0 0 200 84" role="img" aria-label={`Histogram from ${tick(bins[0])} to ${tick(bins.at(-1))}`}>
    {counts.map((v, i) => { const w = 200 / counts.length, h = 66 * v / max; return <rect key={i} x={i * w} width={Math.max(0.5, w - (w > 4 ? 1.5 : 0))} y={68 - h} height={h} rx={w > 6 ? 1.5 : 0}><title>{`${tick(bins[i])} to ${tick(bins[i + 1])}: ${v}`}</title></rect>; })}
    <text x={0} y={81}>{tick(bins[0])}</text><text x={200} y={81} textAnchor="end">{tick(bins.at(-1))}</text>
  </svg>;
}

// A file of the run that isn't an image: what `read_output` gives
function MediaFile({ run_id, item }) {
  const inline = typeof item.text === "string" ? item.text : undefined;
  const { result, error } = useTool("read_output", inline === undefined && item.path ? { run_id, path: text(item.path) } : null);
  if (inline !== undefined) return <pre>{inline}</pre>;
  if (!item.path) return <pre>{JSON.stringify(item.value ?? item, null, 1)}</pre>;
  if (error) return <div className="qa-thumb-empty">{error.message}</div>;
  const data = result?.structuredContent;
  if (!data) return <Loading what={text(item.path)}/>;
  /* oxlint-disable jsx-a11y/media-has-caption -- what a run logged: there are none */
  if (data.kind === "audio" && text(data.new).startsWith("data:audio/")) return <audio controls src={data.new} aria-label={text(item.caption) || text(item.key)}/>;
  if (data.kind === "video" && text(data.new).startsWith("data:video/")) return <video controls loop muted src={data.new} aria-label={text(item.caption) || text(item.key)}/>;
  /* oxlint-enable jsx-a11y/media-has-caption */
  return <pre>{text(data.new).slice(0, 20_000)}</pre>;
}

const Item = ({ run_id, item, name, onOpen }) => <figure>
  {item.kind === "image" ? <button type="button" className="qa-bare" onClick={() => onOpen(text(item.path))} title="Open it, next to the reference's"><MediaImage run_id={run_id} item={item} name={name}/></button>
    : item.kind === "histogram" ? <Histogram item={item}/> : <MediaFile run_id={run_id} item={item}/>}
  {(item.caption || boxGroups(validBoxes(item)).filter(Boolean).length > 0) && <figcaption className="qa-muted">{text(item.caption)}</figcaption>}
</figure>;

function Side({ model, name, run_id, media_key, step, className, onOpen }) {
  const { step: at, items } = itemAt(model, media_key, step);
  const [all, setAll] = useState(false);
  return <div className="qa-media-side">
    <div className="qa-small"><span className={`qa-dot ${className}`}/> {name} {at !== null && at !== step && <span className="qa-muted">at step {at}</span>}</div>
    {items.length === 0 ? <div className="qa-thumb-empty">Nothing logged {at === null ? "yet at this step" : ""}</div> : <div className="qa-media-items">
      {(all ? items : items.slice(0, 4)).map(item => <Item key={`${item._step} ${item.index ?? 0}`} run_id={run_id} item={item} name={name} onOpen={onOpen}/>)}</div>}
    {items.length > 4 && !all && <Button className="qa-quiet" onClick={() => setAll(true)}>{items.length - 4} more</Button>}
  </div>;
}

// onOpen(path): a file of the run, in its viewer
export function MediaViewer({ text: content, ref_text, labels, run_id, reference_run_id, onOpen, fallback }) {
  const now = useMemo(() => parseMedia(content), [content]), reference = useMemo(() => typeof ref_text === "string" ? parseMedia(ref_text) : null, [ref_text]);
  const steps = useMemo(() => mediaSteps(now, reference), [now, reference]);
  const [chosen, setStep] = useState(null);
  const [query, setQuery] = useState("");
  const [count, setCount] = useState(PAGE);
  if (!now.items.length) return fallback("nothing logged in it");
  const step = snap(steps, chosen ?? now.steps.at(-1)) ?? steps[0];
  const keys = groupKeys(Object.keys({ ...now.keys, ...reference?.keys }), key => now.keys[key]?.kind).flatMap(group => group.keys)
    .filter(key => key.toLowerCase().includes(query.trim().toLowerCase()));
  const said = summary(now);
  return <div className="qa-media">
    <div className="qa-row qa-table-bar">
      <Button aria-label="Previous step" disabled={step === steps[0]} onClick={() => setStep(nextStep(steps, step, -1))}><Icon icon="chevron-left" size={12}/></Button>
      <label className="qa-select qa-grow"><span>Step <strong>{step}</strong></span>
        <input type="range" min={0} max={steps.length - 1} value={steps.indexOf(step)} aria-valuetext={`step ${step}`} onChange={event => setStep(steps[Number(event.target.value)])} disabled={steps.length < 2}/></label>
      <Button aria-label="Next step" disabled={step === steps.at(-1)} onClick={() => setStep(nextStep(steps, step, 1))}><Icon icon="chevron-right" size={12}/></Button>
      {keys.length > 4 || query ? <Search value={query} onChange={setQuery} placeholder="Filter"/> : null}
      <span className="qa-muted qa-small">{strings([said])[0]}</span>
    </div>
    {keys.length === 0 && <Empty>Nothing matches “{query}”</Empty>}
    {keys.slice(0, count).map(key => <section key={key}>
      <h3>{key} <span className="qa-muted qa-small">{text(now.keys[key]?.kind ?? reference?.keys[key]?.kind)}</span></h3>
      <div className="qa-media-sides">
        <Side model={now} name={labels.new} run_id={run_id} media_key={key} step={step} className="qa-dot-new" onOpen={onOpen}/>
        {reference && <Side model={reference} name={labels.reference} run_id={reference_run_id} media_key={key} step={step} className="qa-dot-reference" onOpen={onOpen}/>}
      </div>
    </section>)}
    {keys.length > count && <Button onClick={() => setCount(count + PAGE)}>Show {keys.length - count} more</Button>}
  </div>;
}

export default MediaViewer;
