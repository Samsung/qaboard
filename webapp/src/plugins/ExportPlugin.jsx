import { lazy, Suspense, useState } from "react";
import { Button, Tooltip } from "@blueprintjs/core";

export const export_help = "Gather the files matching a pattern from all the runs shown, new and reference, into a new folder";

// The dialog is most of the export's code: it loads when people are about to open it, not with the commit page
const loadDialog = () => import("./ExportDialog");
const ExportDialog = lazy(loadDialog);


// Exports the runs' files to a shared folder. A button opens the dialog.
const ExportPlugin = props => {
  const [open, setOpen] = useState(false);
  // once opened, the dialog stays mounted: its form and the last export stay when it's closed
  const [opened, setOpened] = useState(false);
  return <>
    {/* the focus comes back to the button when the dialog closes: that shouldn't open the tooltip */}
    <Tooltip content={export_help} placement="top" openOnTargetFocus={false}>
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
