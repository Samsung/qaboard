import { useEffect, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";

import { Button, Classes, Icon, Tag, Tooltip } from "@blueprintjs/core";
import MonacoEditor, { MonacoDiffEditor, preloadMonaco } from "../components/MonacoEditor";

import { fileQuery } from "../api/queries";
import { is_same_data } from "../utils/sameData";
import { ViewerError } from "./ViewerStates";
import { useLabels } from "../comparison/useComparison";
import { usePrefsStore } from "../stores/prefs";
import { is_patch, is_prose } from "./fileTypes";
import { Heading } from "../components/headings";

const ansi_pattern = [
  '[\\u001B\\u009B][[\\]()#;?]*(?:(?:(?:[a-zA-Z\\d]*(?:;[a-zA-Z\\d]*)*)?\\u0007)',
  '(?:(?:\\d{1,4}(?:;\\d{0,4})*)?[\\dA-PR-TZcf-ntqry=><~]))'
].join('|');
const ansi_regexp = new RegExp(ansi_pattern, 'g');
const strip_ansi = text => text.replace(ansi_regexp, '');

export const language = (filename = '') => {
  if (is_patch(filename))
    return 'diff';
  if (filename.endsWith('yaml') || filename.endsWith('yml'))
    return 'yaml';
  if (filename.endsWith('json') || filename.endsWith('tuneset0'))
    return 'json';
  if (filename.endsWith('js'))
    return 'javascript';
  if (filename.endsWith('py'))
    return 'python';
  if (filename.endsWith('cde'))
    return 'python';
  return 'plaintext';
}


const editor_options = {
  selectOnLineNumbers: true,
  seedSearchStringFromSelection: true,
  readOnly: true,
};

// Diffs collapse the lines that didn't change, with a few lines of context: click a fold to expand it.
const diff_options = {
  ...editor_options,
  hideUnchangedRegions: { enabled: true },
  // the editor fits the diff: no space under the last line
  scrollBeyondLastLine: false,
  // what the button says, even in a narrow card (Monaco switches to inline under 900 px by default)
  useInlineViewWhenSpaceIsLimited: false,
};


// Files are cached: switching between views doesn't fetch them again.
// The key includes the response type, since other viewers may parse the same file as JSON.
const textFileQuery = (url, { is_running } = {}) => ({
  ...fileQuery(url, { is_running, responseType: 'text' }),
  select: strip_ansi,
});

// "t" pressed outside of inputs, without modifiers
const is_t_key = ev => {
  if (ev.target.nodeName === 'INPUT' || ev.target.nodeName === 'TEXTAREA' || ev.target.isContentEditable)
    return false;
  if (ev.ctrlKey || ev.metaKey || ev.altKey)
    return false;
  return (ev.id || String.fromCharCode(ev.keyCode || ev.charCode)) === "t";
};

const other_side = side => side === 'reference' ? 'new' : 'reference';

const count_lines = text => (text?.match(/\r?\n/g)?.length ?? 0) + 1;
// enough for the longest file, up to max_lines. Outside of the component: the React Compiler fails on Math.min/max there
// Inline, changed lines show twice (removed, then added): count both files' lines then.
const editor_height = (data, max_lines, inline) => {
  const lines = inline ? count_lines(data.new) + count_lines(data.reference) : Math.max(count_lines(data.new), count_lines(data.reference));
  return 18 * Math.min(lines, max_lines) + 10;
};
// Once the diff collapsed the unchanged lines it is shorter, and wrapped lines make it taller: fit it, up to max_lines
const fit_height = (estimate, content_height, max_lines) => content_height === null ? estimate : Math.min(content_height + 10, 18 * max_lines + 10);


// - hide_filename: e.g. when the file's key already titles it (logged media)
// - word_wrap: long lines wrap whatever the file's name (logged texts, inputs). By default notes and logs do, code doesn't
// - alone: a file that isn't a run's (an input): no toolbar of new and reference
// - filename_ref: the compared file's path, when it isn't `filename` (e.g. logged media at another step)
// - has_same_data: whether the files are the same, when the caller knows (else: from the manifests, or the texts)
// - compared_to: what the file is compared with, e.g. "step 10" (by default "the reference")
const text_header_style = { fontSize: 14, lineHeight: '24px', fontWeight: 600, margin: '8px 0 6px' };

const quiet_sides_style = { fontSize: 12, fontWeight: 'normal', background: 'none', padding: 0 };

function GenericTextViewer({ text_url_new, text_url_ref, filename, filename_ref, has_same_data: has_same_data_prop, compared_to = 'the reference', hide_filename = false, word_wrap, renderSideBySide: side_by_side_default, always_show_diff, only_diff, manifests, width, max_lines = 40, language: language_prop, is_running, labels: labels_, alone = false }) {
  const labels = useLabels(labels_);
  const query_new = useQuery(textFileQuery(text_url_new, { is_running }));
  // we don't really care about errors for reference files
  const query_ref = useQuery({ ...textFileQuery(text_url_ref, { is_running }), enabled: !!text_url_new && !!text_url_ref });

  // big files take a while to download: load the editor meanwhile, not after
  useEffect(() => { preloadMonaco() }, []);

  const [shown_left, setShownLeft] = useState("reference");
  const [renderSideBySide, setRenderSideBySide] = useState(side_by_side_default ?? true);
  const editor = useRef(null);
  // People's choice for this kind of text, remembered
  const prose = word_wrap ?? is_prose(filename);
  const wrap_kind = prose ? 'prose' : 'code';
  const wraps = usePrefsStore(state => state.textWrap?.[wrap_kind]) ?? prose;
  const setTextWrap = usePrefsStore(state => state.setTextWrap);
  // height of the content: the diff's is known once Monaco computed it and collapsed the unchanged lines, a wrapped text's
  // once it is laid out
  const [content_height, setContentHeight] = useState(null);

  // Press "t" to switch new and reference, or click their names (phones have no keyboard)
  useEffect(() => {
    const keyboard = ev => {
      if (is_t_key(ev))
        setShownLeft(other_side);
    }
    window.addEventListener("keypress", keyboard, { passive: true });
    return () => window.removeEventListener('keypress', keyboard);
  }, []);

  const is_loaded = !!text_url_new && !query_new.isPending && (!text_url_ref || !query_ref.isPending);
  if (!is_loaded) return <span/>;
  if (query_new.isError && !always_show_diff) return <ViewerError path={filename} error={query_new.error}/>

  const data = {
    new: query_new.data ?? '',
    reference: query_ref.data ?? '',
  };
  if (!data.new && !always_show_diff)
    return <span></span>

  if (only_diff && data.new === data.reference)
    return <span></span>

  // the manifests know the files at the same path in both runs; for others (another step, the same run), the texts do
  const same_path = !filename_ref || filename_ref === filename;
  const has_same_data = has_same_data_prop ?? (same_path
    ? is_same_data(filename, manifests?.new?.[filename], manifests?.reference?.[filename])
    : data.new === data.reference);
  const no_reference = !text_url_ref || !data.reference || (!!text_url_new && text_url_new === text_url_ref);
  const show_diff = !no_reference || always_show_diff;

  const estimated_height = editor_height(data, max_lines, show_diff && !renderSideBySide);
  const height = show_diff || wraps ? fit_height(estimated_height, content_height, max_lines) : estimated_height;
  const editor_language = language_prop || language(filename);
  const editor_element = show_diff
    ? <MonacoDiffEditor
        readonly
        width={width}
        height={height}
        language={editor_language}
        value={shown_left==='reference' ? data.new : data.reference}
        original={shown_left==='reference' ? data.reference : data.new}
        options={{
          ...diff_options, renderSideBySide, wordWrap: wraps ? 'on' : 'off', diffWordWrap: wraps ? 'on' : 'off',
          // screen readers name the editors' text boxes
          originalAriaLabel: `${filename}, ${labels[shown_left === 'reference' ? 'reference' : 'new']}`,
          modifiedAriaLabel: `${filename}, ${labels[shown_left === 'reference' ? 'new' : 'reference']}`,
        }}
        editorDidMount={instance => {
          editor.current = instance;
          // Side by side, Monaco pads the sides to align them: the right side has the diff's height. Inline, it has the removed lines too.
          const modified = instance.getModifiedEditor();
          const fit = () => setContentHeight(modified.getContentHeight());
          modified.onDidContentSizeChange(fit);
          fit();
        }}
      />
    : <MonacoEditor
        readonly
        width={width}
        height={height}
        language={editor_language}
        value={data.new}
        options={{ ...editor_options, ariaLabel: filename, wordWrap: wraps ? 'on' : 'off', scrollBeyondLastLine: !wraps }}
        editorDidMount={instance => {
          const fit = () => setContentHeight(instance.getContentHeight());
          instance.onDidContentSizeChange(fit);
          fit();
        }}
      />

  // what the commit page calls the files' runs, in their colors
  const side = key => <><span aria-hidden style={{ color: labels.colors[key].css }}>●</span> {labels[key]}</>;
  return <>
    {/* a toolbar row, like the image viewer's: smaller than the card's run name and the view's title */}
    {!alone && <Heading look={3} style={text_header_style}>
      {!hide_filename && <span style={{marginRight: "5px"}}>{filename}</span>}
      {show_diff
        ? <Tooltip content={`Swap ${labels.new} and ${labels.reference} (T)`} openOnTargetFocus={false}>
            {/* without the file's name (e.g. in logged media, under the key's), a quiet line */}
            <Tag
              minimal
              interactive
              className={hide_filename ? Classes.TEXT_MUTED : undefined}
              style={hide_filename ? quiet_sides_style : undefined}
              endIcon={<Icon icon="swap-horizontal" size={12}/>}
              onClick={() => setShownLeft(other_side)}
            >
              {side(shown_left)} → {side(other_side(shown_left))}
            </Tag>
          </Tooltip>
        : <Tag>{side('new')}</Tag>}
      {!no_reference && <Button size="small" variant="minimal" style={{marginLeft: "5px", verticalAlign: "bottom"}} icon={renderSideBySide ? "comparison" : "align-justify"} onClick={() => setRenderSideBySide(!renderSideBySide)}>
        {renderSideBySide ? "Side-by-side" : "Inline diff"}
      </Button>}
      <Button size="small" variant="minimal" style={{marginLeft: "5px", verticalAlign: "bottom"}} icon="wrap-lines" active={wraps} aria-pressed={wraps} onClick={() => setTextWrap(wrap_kind, !wraps)}>
        Wrap lines
      </Button>
      {!no_reference && !has_same_data && <Button size="small" variant="minimal" style={{marginLeft: "5px", verticalAlign: "bottom"}} icon="double-chevron-right" onClick={() => editor.current?.goToDiff('next')}>
        Next diff
      </Button>}
      {!no_reference && has_same_data && <Tooltip content={`Same contents as ${compared_to}`}>
        <Tag style={{marginLeft: "5px", verticalAlign: "bottom"}} icon="duplicate" minimal>Identical to {compared_to}</Tag>
      </Tooltip>}
    </Heading>}
    {editor_element}
  </>
}


export default GenericTextViewer;
