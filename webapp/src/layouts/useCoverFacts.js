// What the files of a few runs say about the images of all of them (cover.js), so that the tiles show the same one.
// Decided once per batch, before the first cover shows: the tiles never change their picture as people scroll, sort or
// filter. Most projects declare one image: nothing is listed for them.
import { useEffect, useEffectEvent, useMemo, useState } from "react";
import { useQueries } from "@tanstack/react-query";

import { manifestQuery, manifest_url } from "../api/queries";
import { cover_facts, covers_of, needs_facts, sample_of } from "./cover";

// slow storages: we then decide with the files we have
const patience_ms = 2000;
const no_facts = new Map();
const no_sample = [];

/**
 * batch: what the decision is for (an id): another one decides again. outputs: its runs. The rest is OutputCardsList's.
 * => the facts for rank_covers(), or null: not known yet, covers wait.
 */
export const useCoverFacts = ({ batch, outputs, ref_batch, attention, config, controls }) => {
  const needed = useMemo(() => needs_facts(config, outputs), [config, outputs]);
  const [asked, setAsked] = useState({ batch: null, runs: no_sample });
  // runs that finish later don't change it, but a batch starts without any finished one
  if (needed && (asked.batch !== batch || asked.runs.length === 0)) {
    const runs = sample_of(outputs, attention).map(output => ({ output, output_ref: ref_batch?.outputs?.[output.reference_id] }));
    if (asked.batch !== batch || runs.length > 0) setAsked({ batch, runs });
  }
  const runs = needed ? asked.runs : no_sample;

  // several runs can have the same reference
  const listed = useMemo(() => [...new Map(runs.flatMap(({ output, output_ref }) => [output, output_ref])
    .filter(run => run?.output_dir_url).map(run => [manifest_url(run), run])).entries()], [runs]);
  const manifests = useQueries({
    queries: listed.map(([, run]) => ({ ...manifestQuery(run), refetchInterval: false })),
    combine: queries => ({ data: queries.map(query => query.data), settled: queries.every(query => !query.isLoading) }),
  });
  // `has`: the manifests that count. Those that arrive later would change the covers people see
  const [counted, setCounted] = useState(null);
  const decided = counted?.runs === runs;
  const decide = () => setCounted({ runs, has: manifests.data.map(Boolean) });
  if (!decided && manifests.settled) decide();
  const on_late = useEffectEvent(decide);
  useEffect(() => {
    if (decided) return undefined;
    const timer = setTimeout(() => on_late(), patience_ms);
    return () => clearTimeout(timer);
  }, [decided]);

  const { data } = manifests;
  return useMemo(() => {
    if (!needed) return no_facts;
    if (counted?.runs !== runs) return null;
    const known = new Map(listed.map(([url], index) => [url, counted.has[index] ? data[index] : undefined]));
    return cover_facts(runs.flatMap(({ output, output_ref }) => {
      const manifest = known.get(manifest_url(output));
      return manifest ? [{ ...covers_of({ output, manifest, config, controls }), manifest, manifest_ref: output_ref && known.get(manifest_url(output_ref)) }] : [];
    }));
  }, [needed, runs, listed, counted, data, config, controls]);
};
