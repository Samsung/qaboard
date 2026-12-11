import { lazy, Suspense, useState } from "react";
import { Button, Tooltip } from "@blueprintjs/core";

import { useSharedPaths } from "../hooks";

// where people don't open the server's folders, exports are zips they download
export const export_help = shared => shared
  ? "Gather the files matching a pattern from all the runs shown, new and reference, into a new folder, or a zip you download"
  : "Gather the files matching a pattern from all the runs shown, new and reference, in a zip you download";

// The dialog is most of the export's code: it loads when people are about to open it, not with the commit page
const loadDialog = () => import("./ExportDialog");
const ExportDialog = lazy(loadDialog);


// Exports the runs' files to a shared folder, or in a zip. A button opens the dialog.
const ExportPlugin = props => {
  const [open, setOpen] = useState(false);
  // once opened, the dialog stays mounted: its form and the last export stay when it's closed
  const [opened, setOpened] = useState(false);
  const shared = useSharedPaths();
  return <>
    {/* the focus comes back to the button when the dialog closes: that shouldn't open the tooltip */}
    <Tooltip content={export_help(shared)} placement="top" openOnTargetFocus={false}>
      <Button variant="outlined" icon="export" text="Export" aria-label="Export files"
        onMouseEnter={loadDialog} onFocus={loadDialog}
        onClick={() => { setOpen(true); setOpened(true); }}/>
    </Tooltip>
    {opened && <Suspense fallback={null}>
      <ExportDialog isOpen={open} onClose={() => setOpen(false)} {...props}/>
    </Suspense>}
  </>;
};


export { ExportPlugin };
