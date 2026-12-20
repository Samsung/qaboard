// Copying inputs' full paths: as Linux paths, or as Windows ones when the server has path mappings
// (/api/v1/config path_mappings, e.g. /algo => \\netapp\algo). Without them a Windows path would only flip slashes.
import { Button, ButtonGroup } from "@blueprintjs/core";

import { copyWithToast } from "../utils/clipboard";
import { hasPathMappings, path_to_windows } from "../utils/paths";


// Copies paths, one per line, as Linux or Windows paths (with the server's path mappings: /algo => \\netapp\algo)
export const copyPaths = (paths, { windows = false, what } = {}) => copyWithToast(
  paths.map(path => windows ? path_to_windows(path) : path).join('\n'),
  { what: `${what ?? (paths.length === 1 ? 'the path' : `${paths.length.toLocaleString('en')} paths`)}${windows ? ' (Windows)' : ''}` },
);

// "Copy path", and its Windows path when the server knows how Linux paths map to Windows ones (no button otherwise).
// `label`: the first button's name when it has no text (an icon)
export const CopyPathButtons = ({ paths, text = 'Copy path', what, label, ...props }) => {
  const windows = hasPathMappings();
  return <ButtonGroup>
    <Button icon="duplicate" text={text || undefined} aria-label={label} title={paths.length === 1 ? `Copy ${paths[0]}` : undefined} onClick={() => copyPaths(paths, { what })} {...props}/>
    {/* only where the server maps Linux paths to Windows shares: elsewhere (a cloud server) there is nothing to offer */}
    {windows && <Button text="Windows" title={paths.length === 1 ? path_to_windows(paths[0]) : 'As Windows paths'} onClick={() => copyPaths(paths, { what, windows: true })} {...props}/>}
  </ButtonGroup>;
};
