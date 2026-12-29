// From a run to its input, on the Inputs page, where people annotate: the results' pages only show annotations. The browser's Back is the way back
import { history } from "../routing/router";
import { is_image } from "../viewers/images/utils";
import { inputs_path } from "./api";

// => { text, title, href, open }, null when the server doesn't say which input the run's is (older servers, pipelines)
export const input_link = (output, project) => {
  if (!output?.test_input_public_id || !project) return null;
  const href = inputs_path(project, { input: output.test_input_public_id });
  const annotates = is_image({ path: output.test_input_path ?? '' });
  return {
    text: annotates ? 'Annotate this input' : 'Open this input',
    title: annotates ? 'Opens it on the Inputs page, where you can draw regions and label them. Back comes back here' : 'Opens it on the Inputs page. Back comes back here',
    href,
    open: () => history.push(href),
  };
};
