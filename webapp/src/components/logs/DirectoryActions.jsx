import React from "react";
import { AnchorButton, Button, Classes, MenuItem, Tag, Tooltip } from "@blueprintjs/core";

import { useSharedPaths } from "../../hooks/server";
import { folder_link, folder_url, hasPathMappings } from "../../utils/paths";
import { linuxPath, pathFromUrl, windowsPath } from "../../files/logic";
import { copyWithToast } from "../../utils/clipboard";


// "/s/algo/a%20b/" => "/algo/a b", or with path mappings "\\netapp\algo\a b"
export const directoryPath = (url, { windows = false } = {}) => {
  const path = pathFromUrl(url)
  return windows ? windowsPath(path) : linuxPath(path)
}


// Copies the link to a folder served under /s/. `what` names it: "the output directory"...
export const copyDirectoryLink = (url, { what = 'the folder' } = {}) => copyWithToast(folder_link(url), { what: `the link to ${what}` })


// Copies the path of a folder served under /s/. With path mappings, the Windows path is one click away.
export function copyDirectory(url, { windows = false } = {}) {
  const path = directoryPath(url, { windows })
  const what = windows ? 'the Windows path' : 'the path'
  return copyWithToast(path, {
    what,
    message: <>Copied {what}: <code className={Classes.MONOSPACE_TEXT} style={{ overflowWrap: 'anywhere' }}>{path}</code></>,
    timeout: 4000,
    action: !windows && hasPathMappings() ? { text: 'Copy the Windows path', onClick: () => copyDirectory(url, { windows: true }) } : undefined,
  })
}


// Where people open the server's folders, a folder's path to copy (and its Windows path with path mappings: without
// them, it would only have flipped slashes), else its link (useSharedPaths): the copy buttons of folders decide it here, nowhere else. `what` names the folder in tooltips
// and toasts: "the output directory", "the commit's artifacts"...

// In a menu. `text`: the path's item. Other props go to the items (className, minimal...).
export const CopyFolderMenuItems = ({ url, what, text = 'Copy path', ...props }) => {
  const shared_paths = useSharedPaths()
  if (!shared_paths)
    return <MenuItem {...props} text="Copy link" icon="link" onClick={() => copyDirectoryLink(url, { what })}/>
  const windows = hasPathMappings()
  return <>
    {windows && <MenuItem {...props} text={text} label={<Tag minimal>windows</Tag>} icon="duplicate" onClick={() => copyDirectory(url, { windows: true })}/>}
    <MenuItem {...props} text={text} label={windows ? <Tag minimal>linux</Tag> : undefined} icon="duplicate" onClick={() => copyDirectory(url)}/>
  </>
}

// A button: an icon with a tooltip, or with `text`, labelled ("Copy path", and its Windows twin with path mappings).
// Other props go to the buttons (size, variant, className...).
export const CopyFolderButton = ({ url, what, text = false, placement, ...props }) => {
  const shared_paths = useSharedPaths()
  if (text) {
    if (!shared_paths)
      return <Button {...props} icon="link" onClick={() => copyDirectoryLink(url, { what })}>Copy link</Button>
    const windows = hasPathMappings()
    return <>
      {windows && <Button {...props} icon="duplicate" onClick={() => copyDirectory(url, { windows: true })}>Copy path <Tag minimal>windows</Tag></Button>}
      <Button {...props} icon="duplicate" onClick={() => copyDirectory(url)}>Copy path {windows && <Tag minimal>linux</Tag>}</Button>
    </>
  }
  const label = shared_paths ? `Copy the path of ${what}` : `Copy the link to ${what}`
  return <Tooltip content={label} hoverOpenDelay={300} placement={placement}>
    <Button {...props} icon={shared_paths ? 'duplicate' : 'link'} aria-label={label}
      onClick={() => shared_paths ? copyDirectory(url) : copyDirectoryLink(url, { what })}/>
  </Tooltip>
}


/**
 * Buttons to copy the path of a folder (its link where people don't open the server's folders), and to open it in the
 * file browser. `what` names the folder in tooltips: "the output directory", "the batch directory"...
 */
export const DirectoryActions = ({ url, what = "the output directory" }) => <>
  <CopyFolderButton url={url} what={what} size="small" variant="minimal"/>
  <Tooltip content={`Open ${what}`} hoverOpenDelay={300}>
    <AnchorButton size="small" variant="minimal" icon="folder-shared-open" aria-label={`Open ${what}`} href={folder_url(url)} target="_blank" rel="noopener noreferrer" />
  </Tooltip>
</>
