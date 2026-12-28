import { lazy, Suspense, useState } from "react";
import { Button, Tooltip } from "@blueprintjs/core";

import { useExportDestinations } from "../hooks/server";

// where they go: what the server offers (/api/v1/config's exports.destinations), e.g. folders where people open the
// server's folders, zips they download elsewhere
const where_to = {
  folder: 'into a folder of the shared storage',
  zip: 'in a zip you download',
  bucket: "into the project's bucket",
  agent: 'onto a team machine',
};
export const export_help = destinations => {
  const where = destinations.map(d => where_to[d]).filter(Boolean);
  return `Gather the files matching a pattern from all the runs shown, new and reference, ${where.length > 1 ? `${where.slice(0, -1).join(', ')} or ${where.at(-1)}` : where[0] ?? 'into an export'}`;
};

// The dialog is most of the export's code: it loads when people are about to open it, not with the commit page
const loadDialog = () => import("./ExportDialog");
const ExportDialog = lazy(loadDialog);


// Exports the runs' files to a shared folder, or in a zip. A button opens the dialog.
const ExportPlugin = props => {
  const [open, setOpen] = useState(false);
  // once opened, the dialog stays mounted: its form and the last export stay when it's closed
  const [opened, setOpened] = useState(false);
  const destinations = useExportDestinations();
  return <>
    {/* the focus comes back to the button when the dialog closes: that shouldn't open the tooltip */}
    <Tooltip content={export_help(destinations)} placement="top" openOnTargetFocus={false}>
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
