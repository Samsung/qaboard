// The cheat sheet: keyboard shortcuts, QA-Board's words, the filter syntax and links to the docs.
// Press "?" anywhere (except while typing), or click the help button in the sidebar.
import { createContext, useCallback, useContext, useEffect, useMemo, useState } from "react";
import { AnchorButton, Button, Classes, Dialog, DialogBody, DialogFooter, HTMLTable } from "@blueprintjs/core";
import styled from "styled-components";

import { useSiteConfig } from "../hooks/server";
import { useReleaseNotes } from "../releaseNotes/ReleaseNotes";
import { useFeedback } from "../feedback/Feedback";
import { is_typing } from "../utils/keyboard";

export { is_typing };

const HelpSheetContext = createContext({ open: () => {}, isOpen: false });
export const useHelpSheet = () => useContext(HelpSheetContext);

export const HelpSheetProvider = ({ children }) => {
  const [isOpen, setOpen] = useState(false);
  const open = useCallback(() => setOpen(true), []);
  useEffect(() => {
    const onKeyDown = event => {
      if (event.key !== '?' || event.ctrlKey || event.metaKey || event.altKey || event.defaultPrevented) return;
      if (is_typing(event.target)) return;
      event.preventDefault();
      setOpen(is_open => !is_open);
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, []);
  const value = useMemo(() => ({ open, isOpen }), [open, isOpen]);
  return <HelpSheetContext.Provider value={value}>
    {children}
    <HelpSheet isOpen={isOpen} onClose={() => setOpen(false)}/>
  </HelpSheetContext.Provider>;
};


const Columns = styled.div`
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(330px, 1fr));
  gap: 8px 32px;
  h3 {
    margin: 14px 0 6px;
    font-size: 11px;
    font-weight: 600;
    letter-spacing: 0.6px;
    text-transform: uppercase;
    color: var(--qa-text-muted);
  }
  h3:first-child {
    margin-top: 0;
  }
  table {
    width: 100%;
  }
  td:first-child {
    white-space: nowrap;
    width: 1%;
    padding-right: 12px;
  }
  dl {
    margin: 0;
    display: grid;
    grid-template-columns: auto 1fr;
    gap: 6px 12px;
  }
  dt {
    font-weight: 600;
  }
  dd {
    margin: 0;
  }
`;

const Kbd = ({ children }) => <kbd className={Classes.KEY}>{children}</kbd>;

const Doc = ({ page, children }) => {
  const { docs_root } = useSiteConfig();
  return <a href={`${docs_root}docs/${page}`} target="_blank" rel="noopener noreferrer">{children}</a>;
};

const is_mac = typeof navigator !== 'undefined' && /Mac|iPhone|iPad/.test(navigator.platform ?? '');
const shortcuts = [
  { title: "Everywhere", keys: [
    [<><Kbd>{is_mac ? '⌘' : 'Ctrl'}</Kbd> <Kbd>K</Kbd> or <Kbd>/</Kbd></>, "Search: go to a project, branch, commit, batch or page, or do what this page can do (outside text boxes)"],
    [<Kbd key="?">?</Kbd>, "Open or close this cheat sheet"],
    [<Kbd key="esc">Esc</Kbd>, "Close dialogs and menus"],
    [<><Kbd>{is_mac ? '⌘' : 'Ctrl'}</Kbd> <Kbd>{'\\'}</Kbd></>, "Collapse or expand the sidebar"],
    [<><Kbd>↑</Kbd> <Kbd>↓</Kbd> <Kbd>Enter</Kbd></>, "Pick an item in the batch selector or filter suggestions"],
  ]},
  { title: "Commit page", keys: [
    [<Kbd key="o">o</Kbd>, "Show or hide the view options: visualizations, files to show, viewers, sorting"],
    [<><Kbd>j</Kbd> <Kbd>k</Kbd></>, "Next or previous run: its card, or its outputs next to the metrics tables"],
    [<><Kbd>Shift</Kbd> <Kbd>j</Kbd> <Kbd>k</Kbd></>, "Next or previous section of the run cards (Enter unfolds it)"],
    [<><Kbd>↑</Kbd> <Kbd>↓</Kbd></>, "Metrics tables: open the previous or next run's outputs, once one is open (click a row)"],
    [<><Kbd>Enter</Kbd> <Kbd>Esc</Kbd></>, "Metrics tables: open the outputs of the run with the focus, close them"],
    [<Kbd key="space">Space</Kbd>, "Tiles: hold it to see the reference's image, on the tile under the pointer or with the focus"],
    [<><Kbd>r</Kbd> <Kbd>Shift</Kbd> <Kbd>r</Kbd></>, "Compare with the next or previous reference, when you stacked several"],
    [<><Kbd>{is_mac ? '⌘' : 'Ctrl'}</Kbd> <Kbd>Enter</Kbd></>, "In a row's results or batches: add them to the references. The list stays open, to add several"],
    [<><Kbd>Shift</Kbd> <Kbd>Enter</Kbd></>, "In a row's results or batches: put them in the other row (new's: the reference)"],
    [<><Kbd>{is_mac ? '⌥' : 'Alt'}</Kbd> <Kbd>Enter</Kbd></>, "In new's results: show them as new, keep the current ones as the reference"],
    [<><Kbd>{is_mac ? '⌘' : 'Ctrl'}</Kbd> <Kbd>Z</Kbd></>, "Undo the last change to what's compared, while its message shows"],
    [<><Kbd>F2</Kbd> <Kbd>Del</Kbd></>, "On a row: name its results, in this page and its link. On a reference's: remove it when there are several"],
    [<><Kbd>{is_mac ? '⌥' : 'Alt'}</Kbd> <Kbd>↑</Kbd> <Kbd>↓</Kbd></>, "On a reference's row: move it up or down"],
  ]},
  { title: "Image and text viewers", keys: [
    [<Kbd key="t">t</Kbd>, "Swap new and reference in place, in all the viewers"],
    [<><Kbd>1</Kbd>–<Kbd>4</Kbd></>, "Images: side by side, wipe, single, difference"],
    [<><Kbd>+</Kbd> <Kbd>−</Kbd> <Kbd>0</Kbd></>, "Zoom in, zoom out, fit"],
    [<><Kbd>[</Kbd> <Kbd>]</Kbd></>, "Previous or next region of interest"],
    [<><Kbd>p</Kbd> <Kbd>f</Kbd></>, "Pixel values, full screen"],
    [<Kbd key="c">c</Kbd>, "Images: compare with the reference, or the file picked last in the vs menu"],
    [<Kbd key="h">h</Kbd>, "Blind test: the images in a random order, h again reveals them, then ends it"],
  ]},
  { title: "Videos (hover or click a player)", keys: [
    [<Kbd key="space">Space</Kbd>, "Play or pause"],
    [<><Kbd>←</Kbd> <Kbd>→</Kbd></>, "Previous or next frame; with Shift, one second"],
    [<><Kbd>&lt;</Kbd> <Kbd>&gt;</Kbd></>, "Slower or faster"],
    [<><Kbd>+</Kbd> <Kbd>−</Kbd> <Kbd>0</Kbd></>, "Zoom in, zoom out, fit"],
    [<><Kbd>1</Kbd>–<Kbd>4</Kbd></>, "Side by side, wipe, single, difference"],
    [<><Kbd>n</Kbd> <Kbd>Shift</Kbd> <Kbd>n</Kbd></>, "Next or previous frame where the videos differ most"],
    [<><Kbd>t</Kbd> <Kbd>h</Kbd> <Kbd>m</Kbd></>, "Swap, blind test, mute"],
  ]},
  { title: "Logged media (click in the section first)", keys: [
    [<><Kbd>←</Kbd> <Kbd>→</Kbd></>, "Previous or next logged step, for all the runs of the page"],
    [<><Kbd>↑</Kbd> <Kbd>↓</Kbd></>, "Previous or next sample of the key"],
    [<Kbd key="space">Space</Kbd>, "Flip new and reference in place, one image per sample (Esc: both again)"],
    [<><Kbd>e</Kbd> <Kbd>f</Kbd></>, "The sample across the steps, in the image viewer full screen"],
    [<Kbd key="?">?</Kbd>, "The section's shortcuts"],
  ]},
  { title: "Test lists", keys: [
    [<><Kbd>Ctrl</Kbd> <Kbd>S</Kbd></>, "Save the batches file (⌘ S on macOS)"],
  ]},
];

const HelpSheet = ({ isOpen, onClose }) => {
  const { docs_root, support_url } = useSiteConfig();
  const { open: openReleaseNotes } = useReleaseNotes();
  const { open: openFeedback } = useFeedback();
  return <Dialog
    isOpen={isOpen}
    onClose={onClose}
    title="Cheat sheet"
    icon="help"
    style={{ width: 860, maxWidth: 'calc(100vw - 32px)' }}
  >
    <DialogBody>
      <Columns>
        <div>
          {shortcuts.map(({ title, keys }) => <div key={title}>
            <h3>{title}</h3>
            <HTMLTable compact>
              <tbody>
                {keys.map(([key, what], idx) => <tr key={idx}><td>{key}</td><td>{what}</td></tr>)}
              </tbody>
            </HTMLTable>
          </div>)}
          <p className={Classes.TEXT_MUTED} style={{ marginTop: 10 }}>Shortcuts are ignored while you type in a text box.</p>
        </div>
        <div>
          <h3>Words</h3>
          <dl>
            <dt>Test</dt><dd>An input with a configuration, like <code>facade.png</code> at <code>low-light</code>.</dd>
            <dt>Run</dt><dd>One test, run on one commit and platform. It has output files, metrics and a log.</dd>
            <dt>Batch</dt><dd>A commit's runs with the same label. <strong>default</strong> is the one your CI runs; tuning experiments and your own runs get their own.</dd>
            <dt>Test list</dt><dd>Tests listed under a name, like <code>ci</code>: what a batch runs. <Doc page="batches-running-on-multiple-inputs">Test lists</Doc></dd>
            <dt>New, reference</dt><dd>Each run is compared with the reference's run of the same test. <Doc page="user-guide/comparing-results">References</Doc></dd>
            <dt>Milestone</dt><dd>A commit's batch kept as a reference: a release, a benchmark.</dd>
            <dt>Target</dt><dd>A metric's goal, declared by your code or metrics file: tables and the Summary color runs that meet it. <Doc page="computing-quantitative-metrics">Metrics</Doc></dd>
            <dt>Artifacts</dt><dd>The files QA-Board needs to run a commit again: build, models, scripts. Your CI saves them. <Doc page="storage/artifacts">Artifacts</Doc></dd>
          </dl>
          <p style={{ marginTop: 8 }}><Doc page="get-started/concepts">How they fit together, in one picture</Doc></p>
          <h3>Filtering runs</h3>
          <p>
            <code>night indoor</code> both words, <code>-night</code> excludes, <code>2X5|GW1</code> regular expression,{" "}
            <code>threshold=0.5</code> or <code>threshold&gt;0.5</code> tuning parameter, <code>fail</code>, <code>running</code>, <code>id:1234</code>.{" "}
            <Doc page="user-guide/finding-results#filter-syntax">Filter syntax</Doc>
          </p>
          <h3>Searching commits</h3>
          <p>
            Words match the hash, message, committer, branch or batches. <code>branch:</code>, <code>committer:</code>,{" "}
            <code>batch:</code>, <code>message:</code> and <code>id:</code> look at one field. <Doc page="user-guide/finding-results#searching-commits">Searching commits</Doc>
          </p>
        </div>
      </Columns>
    </DialogBody>
    <DialogFooter actions={<>
      <Button variant="minimal" icon="chat" text="Send feedback" onClick={() => { onClose(); openFeedback('cheat-sheet'); }}/>
      {support_url && <AnchorButton variant="minimal" icon="help" text="Ask for help" href={support_url} target="_blank" rel="noopener noreferrer"/>}
      <Button variant="minimal" icon="clean" text="What's new" onClick={() => { onClose(); openReleaseNotes('cheat-sheet'); }}/>
      <AnchorButton intent="primary" icon="manual" text="User guide" href={`${docs_root}docs/user-guide/overview`} target="_blank" rel="noopener noreferrer"/>
    </>}>
      <span className={Classes.TEXT_MUTED}>Hover almost anything for an explanation.</span>
    </DialogFooter>
  </Dialog>;
};
