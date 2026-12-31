import { useQuery } from "@tanstack/react-query";

import { fileQuery } from "../api/queries";
import { html_base_url } from "./htmlDocument";
import { run_file_url } from "../utils/paths";
import { HtmlFrame } from "./HtmlFrame";
import { ViewerError, ViewerLoading } from "./ViewerStates";
import { useLabels } from "../comparison/useComparison";
import { useSiteConfig } from "../hooks/server";
import { useHeadingLevel } from "../components/headings";


// like the image viewer's (src/image-viewer/ImageViewer.jsx), with room for the card's header
const DEFAULT_MAX_HEIGHT = 'max(400px, calc(100vh - 160px))';

// Files are cached: switching between views doesn't fetch them again
const htmlQuery = (url, is_running) => fileQuery(url, { is_running, responseType: 'text' });

const HtmlViewer = ({ path, path_ref = path, output_new, output_ref, style, labels: labels_ }) => {
  const labels = useLabels(labels_);
  const { sandbox_html } = useSiteConfig();
  // the files' sides, under the run's name
  const level = Math.min(useHeadingLevel(), 6);
  const url_new = run_file_url(output_new, path);
  const has_reference = !!output_ref?.output_dir_url;
  const url_ref = url_new && run_file_url(output_ref, path_ref);
  const query_new = useQuery(htmlQuery(url_new, output_new?.is_running));
  // we don't really care about errors for reference outputs
  const query_ref = useQuery(htmlQuery(url_ref, output_ref?.is_running));

  if (!url_new || query_new.isPending || (url_ref && query_ref.isPending)) return <ViewerLoading height="150px"/>;
  if (query_new.isError) return <ViewerError path={path} error={query_new.error}/>

  // as wide as the card. Not taller than the window: a report as wide as the card can get very tall, e.g. a figure
  // that keeps its aspect ratio. Visualizations change it with `style: {maxHeight: 2000px}` (or `none`), or `height`.
  const width = style?.width || '100%';
  const maxHeight = style?.maxHeight ?? style?.height ?? DEFAULT_MAX_HEIGHT;
  // what the commit page calls them, in their colors
  const Tag = `h${level}`;
  const heading = key => <Tag className={level === 3 ? undefined : 'qa-h3'}><span aria-hidden style={{ color: labels.colors[key].css }}>●</span> {labels[key]}</Tag>;
  // a report wider than the card scrolls in its box, rather than the page
  const box = { overflowX: 'auto' };
  return <>
    {has_reference && heading('new')}
    <div style={box}><HtmlFrame html={query_new.data ?? ""} base={html_base_url(output_new.output_dir_url, path)} width={width} maxHeight={maxHeight} title={`${path} (${labels.new})`} isolate={sandbox_html}/></div>
    {has_reference && <>
      {heading('reference')}
      <div style={box}><HtmlFrame html={query_ref.data || ""} base={html_base_url(output_ref.output_dir_url, path_ref)} width={width} maxHeight={maxHeight} title={`${path} (${labels.reference})`} isolate={sandbox_html}/></div>
    </>}
  </>
}


export default HtmlViewer;
