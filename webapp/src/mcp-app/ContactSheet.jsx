// The same image of every run of a batch, small, next to the reference's: what changed is seen at a glance
import { useMemo, useState } from "react";

import { useTool } from "./useTool";
import { changeOf, badness, finite, list, number, runName, strings, text } from "./format";
import { kindOf } from "./files";
import { useMemory } from "./nav";
import { useOpenRun } from "./runs";
import { Button, Choice, Empty, Loading, Search, Select, Status } from "./ui";
import { rowFilter } from "./table";

const PAGE = 16;  // the server makes 32 at a time: new and reference
const SIZE = 320;
const safe = image => /^data:image\/(png|jpeg|webp|gif);base64,/.test(image ?? "") ? image : null;

const Thumb = ({ image, name }) => image?.error ? <span className="qa-thumb-empty" title={text(image.error)}>no image</span>
  : safe(image?.image) ? <img src={image.image} alt={name} loading="lazy"/> : <span className="qa-thumb-empty"><span className="qa-spinner"/></span>;

// What tells apart the runs of a tuning
const settings = (run, params) => params.filter(name => run.params?.[name] !== undefined).map(name => `${name} ${text(run.params[name])}`).join(", ");

function Page({ runs, path, side, open, all, metric, m, params }) {
  const ids = [...new Set(runs.flatMap(run => [side !== "reference" && run.run_id, side !== "new" && run.reference_run_id]).filter(id => id || id === 0))];
  const { result, error } = useTool("thumbnails", ids.length ? { run_ids: ids, path, size: SIZE } : null);
  const images = useMemo(() => new Map(list(result?.structuredContent?.images).map(image => [String(image.run_id), image])), [result]);
  if (error) return <Empty>{error.message}</Empty>;
  return runs.map(run => {
    const change = metric && changeOf(metric, run.new?.[m], run.ref?.[m], Array.isArray(run.same) && run.same.includes(m));
    return <button type="button" className="qa-tile" key={run.run_id} onClick={() => open(run, all, { tab: "outputs", path })} title={runName(run)}>
      <span className="qa-tile-images">
        {side !== "reference" && <Thumb image={images.get(String(run.run_id))} name={`new: ${runName(run)}`}/>}
        {side !== "new" && run.reference_run_id && <Thumb image={images.get(String(run.reference_run_id))} name={`reference: ${runName(run)}`}/>}
      </span>
      <span className="qa-tile-name"><span className="qa-ellipsis">{runName(run)}</span>{run.status !== "finished" && <Status status={run.status} short reason={run.reason}/>}</span>
      {params.length > 0 && <span className="qa-small qa-ellipsis" title={settings(run, params)}>{settings(run, params)}</span>}
      {metric && <span className="qa-small qa-muted">{text(metric.label)} {number(run.new?.[m], metric.suffix, metric.scale)} {change && change.verdict !== "same" && <span className={`qa-${change.verdict}`}>{change.text}</span>}</span>}
    </button>;
  });
}

export function ContactSheet({ id, data }) {
  const open = useOpenRun();
  const metrics = useMemo(() => list(data.metrics), [data.metrics]);
  const all = useMemo(() => list(data.runs), [data.runs]);
  const params = useMemo(() => strings(data.params), [data.params]);
  // the images of a run that worked: runs of a batch write the same files
  const example = all.find(run => run.status === "finished") ?? all.find(run => run.status === "missed") ?? all[0];
  const files = useTool("look_at_output", example ? { run_id: example.run_id, compare_with_reference: false } : null);
  const paths = useMemo(() => list(files.result?.structuredContent?.files).filter(file => kindOf(file) === "image").map(file => text(file.path)), [files.result]);
  const has_reference = all.some(run => run.reference_run_id);
  const [chosen, setPath] = useMemory(`${id} path`, null);
  const [side, setSide] = useMemory(`${id} side`, "both");
  const [by, setBy] = useMemory(`${id} by`, "");
  const [query, setQuery] = useMemory(`${id} query`, "");
  const [pages, setPages] = useState(1);
  const m = metrics.findIndex(of => of.metric === by), metric = metrics[m];
  const runs = useMemo(() => {
    const at = metrics.findIndex(of => of.metric === by), sorts = metrics[at];
    const kept = all.filter(rowFilter(query, [{ key: "run", name: "run", value: runName }, { key: "status", name: "status", value: run => text(run.status) },
      ...params.map(name => ({ key: name, name, value: run => run.params?.[name] })), ...metrics.map((x, i) => ({ key: text(x.metric), name: text(x.label), numeric: true, value: run => run.new?.[i] }))]));
    if (!sorts) return kept;
    const order = run => { const c = changeOf(sorts, run.new?.[at], run.ref?.[at], Array.isArray(run.same) && run.same.includes(at)); return c ? badness(sorts, c) : finite(run.new?.[at]) ? -1e9 : -1e10; };
    return kept.toSorted((a, b) => order(b) - order(a));
  }, [all, query, metrics, by, params]);
  if (!example) return <Empty>No runs</Empty>;
  if (files.error) return <Empty>{files.error.message}</Empty>;
  if (!files.result) return <Loading what="the images"/>;
  if (!paths.length) return <Empty>These runs have no images. Their other files are on each run&apos;s page.</Empty>;
  const path = paths.includes(chosen) ? chosen : paths[0];
  const shown = runs.slice(0, pages * PAGE);
  return <>
    <div className="qa-row qa-table-bar">
      <Select label="Image" value={path} onChange={setPath}>{paths.map(p => <option key={p}>{p}</option>)}</Select>
      {has_reference && <Choice label="Which images" value={side} onChange={setSide} options={[["both", "Both"], ["new", "New"], ["reference", "Reference"]]}/>}
      <Select label="Sort" value={by} onChange={value => setBy(value ?? "")}><option value="">as in the batch</option>{strings(metrics.map(x => x.metric)).map(name => <option key={name} value={name}>worst {name} first</option>)}</Select>
      {all.length > 6 && <Search value={query} onChange={setQuery} placeholder={params.length ? `Filter runs: ${params[0]}=…` : "Filter runs"}/>}
    </div>
    <div className={`qa-tiles${side === "both" && has_reference ? " qa-tiles-wide" : ""}`}>
      {Array.from({ length: Math.ceil(shown.length / PAGE) }, (_, i) => <Page key={`${path} ${by} ${query} ${i}`} runs={shown.slice(i * PAGE, (i + 1) * PAGE)} all={runs} path={path} side={has_reference ? side : "new"} open={open} metric={metric} m={m} params={params}/>)}
    </div>
    {runs.length > shown.length && <div className="qa-row qa-center"><Button onClick={() => setPages(pages + 1)}>Show more ({runs.length - shown.length} left)</Button></div>}
    {!runs.length && <Empty>No run matches “{query}”</Empty>}
  </>;
}

export default ContactSheet;
