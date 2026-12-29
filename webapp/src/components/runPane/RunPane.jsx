// The run pane: a run's outputs next to the metrics tables, docked on the right of the commit page. The same card as in
// Visualizations, with every viewer. The page stays usable: people step through its runs, the pane follows.
// Which run it is, and how to go to the next: src/routing/currentRun.js. Nothing here knows about tables.
// When the page is too narrow for both, the pane covers it; on phones it takes the whole screen.
import { useContext, useEffect, useLayoutEffect, useRef, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import styled from "styled-components";
import { AnchorButton, Button, Classes, Tooltip } from "@blueprintjs/core";

import { attention_sentence, attention_text } from "../../attention/text";
import { KindDot } from "../../attention/Reason";
import { manifestQuery } from "../../api/queries";
import { OpensRunsContext, closeRun, restore_place, stepRun, useCurrentRun } from "../../routing/currentRun";
import { several_shown } from "../../comparison/sides";
import { useSides } from "../../comparison/useComparison";
import { history } from "../../routing/router";
import { url_for_selection } from "../../routing/selection";
import { is_named, ref } from "../../publicIds";
import { is_running } from "../../runs/runStatus";
import { usePrefsStore } from "../../stores/prefs";
import { RunsLayoutContext, is_dense, layout_in_url } from "../../layouts/layout";
import { OutputCard } from "../../viewers/OutputCard";
import { runName } from "../../utils/runName";
import { SectionErrorBoundary } from "../ErrorFallback";
import { Heading, HeadingLevel } from "../headings";
import { ResizeHandle } from "../ResizeHandle";
import { RunName } from "../runNames";
import { NonIdealState } from "../states";
import { useRunPaneKeys } from "./keys";
import { shrink_to_tile } from "./transition";

const space_variable = '--qa-run-pane-space';
const Kbd = ({ children }) => <kbd className={Classes.KEY} style={{ marginLeft: 6 }}>{children}</kbd>;

const Aside = styled.aside`
  position: fixed;
  bottom: 0;
  z-index: 18;
  box-sizing: border-box;
  display: flex;
  flex-direction: column;
  background: var(--qa-surface);
  border-left: 1px solid var(--qa-border);
  animation: qa-run-pane-in 150ms cubic-bezier(0, 0, 0.2, 1);
  @keyframes qa-run-pane-in {
    from { transform: translateX(24px); opacity: 0; }
  }
  @media (prefers-reduced-motion: reduce) {
    animation: none;
  }
  &[data-overlay] {
    box-shadow: -4px 0 16px rgba(17, 20, 24, 0.2);
  }
  .bp6-dark &[data-overlay] {
    box-shadow: -4px 0 16px rgba(0, 0, 0, 0.5);
  }
  /* phones: over the page's header, the feedback and the options' buttons too. Not above 20, the z-index of Blueprint's
     overlays: they come later in the page, so its menus and dialogs show over it */
  &[data-phone] {
    z-index: 20;
    border-left: none;
    box-shadow: none;
    padding-bottom: env(safe-area-inset-bottom);
  }
`;

const Header = styled.div`
  flex: none;
  padding: 6px 8px 8px 16px;
  border-bottom: 1px solid var(--qa-border);
  .run-pane-title {
    display: flex;
    align-items: center;
    gap: 8px;
    min-height: 28px;
  }
  .run-pane-title .${Classes.HEADING} {
    flex: 1 1 auto;
    min-width: 0;
    margin: 0;
    font-size: 14px;
    line-height: 20px;
    font-weight: 600;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  .run-pane-title .${Classes.HEADING}:focus {
    outline: none;
  }
  .run-pane-title .${Classes.HEADING}:focus-visible {
    outline: 2px solid var(--qa-intent-primary);
    outline-offset: 2px;
    border-radius: 2px;
  }
  .run-pane-actions {
    flex: none;
    display: flex;
    align-items: center;
    gap: 2px;
  }
  .run-pane-position {
    margin-right: 4px;
    font-size: 12px;
    font-variant-numeric: tabular-nums;
    white-space: nowrap;
    color: var(--qa-text-muted);
  }
  /* why the run matters: one line, whatever it says, so that the card under it stays where it is from run to run */
  .run-pane-reason {
    margin: 0;
    padding-right: 8px;
    font-size: 12px;
    line-height: 18px;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
    color: var(--qa-text-secondary);
  }
  .run-pane-reason strong {
    font-weight: 600;
    color: var(--qa-text);
  }
  .qa-kind-dot {
    margin-right: 7px;
  }
`;

// Only the body scrolls. The card is flat in it: the pane is its frame.
const Body = styled.div`
  flex: 1;
  min-height: 0;
  overflow: auto;
  overscroll-behavior: contain;
  scrollbar-width: thin;
  scrollbar-color: var(--qa-border) transparent;
  /* what stays at the top of cards is under the pane's header, not the page's */
  --qa-sticky-top: 0px;
  padding: 8px 16px 24px;
  .bp6-card.output-card {
    padding: 0;
    margin: 0;
    border-radius: 0;
    background: none;
    box-shadow: none;
  }
  /* the previous run, until the next one is ready: dimmed only if it takes a moment */
  & > div {
    transition: opacity 100ms;
  }
  &[aria-busy="true"] > div {
    opacity: 0.45;
    transition: opacity 150ms 200ms;
  }
`;


const files_of = run => [run?.output, run?.output_ref].filter(output => !!output?.output_dir_url);

// The run whose card shows: the previous one until the next one's files are listed, so that nothing jumps, and until
// people pause when they hold an arrow
const quick = 180;
const useReadyRun = run => {
  const queryClient = useQueryClient();
  const [ready, setReady] = useState(run);
  const last_step = useRef(0);
  const same = ready.output.id === run.output.id;
  // its data can change: it finished, another reference...
  const shown = same ? run : ready;
  useEffect(() => {
    if (same) return undefined;
    let cancelled = false;
    const holding = performance.now() - last_step.current < quick;
    last_step.current = performance.now();
    const load = async () => {
      // prefetchQuery doesn't fail: the card says what it could not load
      await Promise.all(files_of(run).map(output => queryClient.prefetchQuery(manifestQuery(output))));
      if (!cancelled) setReady(run);
    };
    const timer = holding ? setTimeout(load, quick) : null;
    if (!holding) load();
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [same, run, queryClient]);
  return shown;
};

// The files of the runs before and after are listed ahead
const usePrefetchNeighbours = ({ neighbours, batches, enabled }) => {
  const queryClient = useQueryClient();
  const key = neighbours.join(' ');
  useEffect(() => {
    if (!enabled || !key) return undefined;
    const timer = setTimeout(() => {
      for (const id of key.split(' ')) {
        const output = Object.values(batches.new_batch?.outputs ?? {}).find(output => is_named(output, id));
        const output_ref = batches.ref_batch?.outputs?.[output?.reference_id];
        // the files of running runs change: they're listed when people get there
        for (const run of files_of({ output, output_ref })) if (!is_running(run)) queryClient.prefetchQuery(manifestQuery(run));
      }
    }, quick);
    return () => clearTimeout(timer);
  }, [enabled, key, batches.new_batch, batches.ref_batch, queryClient]);
};


/**
 * run, layout: useRunPane's. top: the height of the page's fixed header.
 * reference: what the page calls the reference. selected_views: the page's.
 * The rest is OutputCardsList's: the card is the same as in Visualizations.
 */
export const RunPane = ({
  run, layout, top, reference, selected_views, new_batch, ref_batch, new_commit: commit,
  // of the list of cards. The pane's header says why the run matters: not its card again
  sections: _sections, attention: _attentions,
  ...card_props
}) => {
  const { project, metrics: { available_metrics } } = card_props;
  const { output, attention } = run;
  const { shown, index, previous, next } = useCurrentRun();
  const setWidth = usePrefsStore(state => state.setRunPaneWidth);
  const [dragged, setDragged] = useState(null);
  const aside = useRef(null);
  const body = useRef(null);
  useRunPaneKeys(body);

  // The page makes room for the pane, and people keep the run they opened (or closed) under their pointer. The View
  // options may fold at the same time: without their animation, that would move the page under it.
  const { space } = layout;
  useLayoutEffect(() => {
    const area = aside.current?.closest('.qa-content-area');
    if (!area) return undefined;
    const without_animation = change => {
      area.style.transition = 'none';
      change();
      restore_place();
      // the options lay out in the same render, maybe after us
      requestAnimationFrame(() => {
        restore_place({ done: true });
        area.style.transition = '';
      });
    };
    without_animation(() => area.style.setProperty(space_variable, `${space}px`));
    return () => without_animation(() => area.style.removeProperty(space_variable));
  }, [space]);

  const ready = useReadyRun(run);
  const busy = ready.output.id !== output.id;
  usePrefetchNeighbours({ neighbours: [next, previous].filter(id => id !== null), batches: { new_batch, ref_batch }, enabled: !busy });

  const { label, text, detail } = attention_text(attention, available_metrics, reference);
  const sentence = attention_sentence(attention, available_metrics, reference);
  // with several references shown, which one the change is with
  const versus = several_shown(useSides()) && attention.change ? ` vs ${reference}` : '';
  const name = runName(output);
  const position = index >= 0 ? `${index + 1} of ${shown.length}` : null;

  // each run's card: By parameters has one per test, maybe on another run. From tiles or rows, the cards
  const from_visualizations = is_dense(useContext(RunsLayoutContext)) && !!selected_views?.includes('visualizations');
  const cards_url = () => url_for_selection({
    selected_views: 'visualizations', by_parameters: undefined, current_run: ref(output),
    ...(from_visualizations ? { layout: layout_in_url('cards') } : {}),
  }, window.location);
  const cards = cards_url();
  const goToCards = event => {
    // let the browser open new tabs
    if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    history.push(cards_url());
  };

  return <Aside
    ref={aside}
    id="run-pane"
    aria-label="Run outputs"
    data-overlay={layout.overlay || undefined}
    data-phone={layout.phone || undefined}
    style={{ top: layout.phone ? 0 : top, right: layout.right, width: layout.phone ? '100%' : dragged ?? layout.width }}
  >
    {!layout.phone && <ResizeHandle
      label="Resize the run's outputs"
      width={layout.width}
      dragged={dragged}
      min={layout.min}
      max={layout.max}
      onDrag={setDragged}
      onResize={setWidth}
      onReset={() => setWidth(null)}
    />}
    {/* the run's name has its menu, like in the tables: it's open here already */}
    <OpensRunsContext value={null}>
    <HeadingLevel level={2}>
      <Header>
        <div className="run-pane-title">
          {/* Enter on the run's row again goes here */}
          <Heading look={5} tabIndex={-1} data-run-pane-title title={name}>
            <RunName output={output} project={project} commit={commit}/>
          </Heading>
          <div className="run-pane-actions">
            {position
              ? <span className="run-pane-position">{position}</span>
              : <span className="run-pane-position" title="The filters leave this run out">not in the list</span>}
            <Tooltip content={<>Previous run<Kbd>↑</Kbd></>} placement="bottom">
              <Button icon="chevron-up" variant="minimal" size="small" aria-label="Previous run" disabled={previous === null} onClick={() => stepRun(-1)}/>
            </Tooltip>
            <Tooltip content={<>Next run<Kbd>↓</Kbd></>} placement="bottom">
              <Button icon="chevron-down" variant="minimal" size="small" aria-label="Next run" disabled={next === null} onClick={() => stepRun(1)}/>
            </Tooltip>
            <Tooltip content={from_visualizations ? 'Show its card, among the other runs' : 'Show it in Visualizations, among the other runs'} placement="bottom">
              <AnchorButton role="link" icon="media" variant="minimal" size="small" aria-label={from_visualizations ? 'Show its card' : 'Show it in Visualizations'} href={`${cards.pathname}?${cards.search}`} onClick={goToCards}/>
            </Tooltip>
            <Tooltip content={<>Close<Kbd>Esc</Kbd></>} placement="bottom-end">
              <Button icon="cross" variant="minimal" size={layout.phone ? 'medium' : 'small'} aria-label="Close the run's outputs" onClick={() => shrink_to_tile(closeRun)}/>
            </Tooltip>
          </div>
        </div>
        <p className="qa-kind run-pane-reason" data-kind={attention.kind} title={sentence}>
          <KindDot/>
          <strong>{label}{versus}</strong>{text && <> · {text}</>}{detail && <> ({detail})</>}
        </p>
        <div className="qa-sr-only" aria-live="polite">{[name, position, sentence].filter(Boolean).join(', ')}</div>
      </Header>
      <Body ref={body} aria-busy={busy}>
        <div>
          {ready.output.is_pending && !is_running(ready.output)
            ? <NonIdealState icon="time" title="This run hasn't started yet" description="Its outputs show here once it runs."/>
            : <SectionErrorBoundary title="this run">
              <OutputCard
                {...card_props}
                commit={commit}
                viewable
                in_pane
                output_type={ready.output.output_type}
                output_new={ready.output}
                output_ref={ready.output_ref}
              />
            </SectionErrorBoundary>}
        </div>
      </Body>
    </HeadingLevel>
    </OpensRunsContext>
  </Aside>;
};
