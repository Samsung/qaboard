// The JUnit viewer in QA-Board: downloads the run's report and the reference run's for the standalone viewer,
// JunitReport.jsx, with the names and colors of what the page compares.
import { useQuery } from "@tanstack/react-query";

import { fileQuery } from "../../api/queries";
import { toaster } from "../../toaster";
import { useLabels } from "../../hooks";
import { ViewerError, ViewerLoading } from "../ViewerStates";
import { JunitReport as Report } from "./JunitReport";

const copied = test => toaster.show({ message: `Copied ${test.id}`, icon: 'duplicate', timeout: 2000 });

// The report with the page's labels, for the app's pages that have the XML already
export const JunitReport = ({ labels, ...props }) => <Report {...props} labels={useLabels(labels)} onCopied={copied}/>;

// The visualization: the run's report, and the reference run's
const JunitViewer = ({ output_new, output_ref, path, labels, height }) => {
  const url_new = output_new?.output_dir_url && path ? `${output_new.output_dir_url}/${path}` : undefined;
  const url_ref = url_new && output_ref?.output_dir_url ? `${output_ref.output_dir_url}/${path}` : undefined;
  const query_new = useQuery(fileQuery(url_new, { is_running: output_new?.is_running, responseType: 'text' }));
  // without the reference's report, we show the new one alone
  const query_ref = useQuery(fileQuery(url_ref, { is_running: output_ref?.is_running, responseType: 'text' }));
  if (query_new.isError) return <ViewerError path={path} error={query_new.error}/>;
  if (!url_new || query_new.isPending || (url_ref && query_ref.isPending)) return <ViewerLoading height={height}/>;
  return <JunitReport
    xml={query_new.data} ref_xml={query_ref.isSuccess ? query_ref.data : null} labels={labels} path={path}
    height={height ? parseInt(height, 10) || undefined : undefined}
  />;
};

export default JunitViewer;
