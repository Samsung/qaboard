import GenericTextViewer from "./text";
import { is_running } from "../runs/runStatus";
import { loadable } from "../utils/loadable";
import { run_file_url } from "../utils/paths";
import { ViewerLoading } from "./ViewerStates";

const GroundTruthText = loadable(() => import('./text/GroundTruthText'), { fallback: () => <ViewerLoading/> });

// path_ref: the reference's file, when it isn't at the same path (e.g. logged media at another step)
// path_groundtruth: a file of the new run, the text as it should be
const TextViewer = ({ output_new, output_ref, path, path_ref, path_groundtruth, ...props }) => {
  const has_groundtruth = !!path_groundtruth && (!props.manifests?.new || !!props.manifests.new[path_groundtruth]);
  if (has_groundtruth) return <GroundTruthText output_new={output_new} output_ref={output_ref} path={path} path_ref={path_ref} path_groundtruth={path_groundtruth} {...props}/>;
  return <>
    {path_groundtruth && <div className="bp6-text-muted" style={{ fontSize: 12 }}>This run has no <code>{path_groundtruth}</code>.</div>}
    <GenericTextViewer
      text_url_new={run_file_url(output_new, path)}
      text_url_ref={run_file_url(output_ref, path_ref ?? path)}
      filename={path}
      filename_ref={path_ref}
      is_running={is_running(output_new) || is_running(output_ref)}
      {...props}
    />
  </>;
}


export default TextViewer;
