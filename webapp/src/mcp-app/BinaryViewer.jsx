// Binary files, read by parts through the server's tools (`read_output`, `read_files`): the app has no network, and files can
// have gigabytes. An answer of a tool has a few MB at most.
import { useState } from "react";

import { BinaryReport } from "../viewers/binary/BinaryReport";
import { ranged_source } from "../viewers/binary/source";

import { callTool } from "./host";
import { text } from "./format";

// APP_BYTES in qaboard/evidence/answers.py, in whole blocks
const LARGEST_REQUEST = 60 * 64 * 1024;
// Through the chat's host, in base64: more would take minutes
const LARGEST_WHOLE = 64 * 1024 * 1024;

const decode = base64 => Uint8Array.from(atob(base64), c => c.charCodeAt(0));

const source_of = (size, name, args) => ranged_source({
  size, largest_request: LARGEST_REQUEST, largest_whole: LARGEST_WHOLE,
  fetch_range: async (from, to) => {
    const { structuredContent } = await callTool(name, { ...args, part: [from, to] }, { keep: false });
    return decode(text(structuredContent?.bytes));
  },
});

const OPTIONS = ["layout", "struct", "skip", "lens", "colormap", "frame"];

// data: what read_output or read_files answered. compared: the two files, when they aren't a run's
// layout: how the model said to read them. Its guesses are ours too
export function BinaryViewer({ data, compared, layout, labels, height }) {
  const { sizes, path, run_id, reference_run_id } = data;
  const [sources] = useState(() => {
    const has_reference = typeof sizes?.reference === "number";
    if (compared) return [source_of(sizes.new, "read_files", { ...compared, side: "new" }), has_reference ? source_of(sizes.reference, "read_files", { ...compared, side: "reference" }) : null];
    return [source_of(sizes.new, "read_output", { run_id, path }), has_reference ? source_of(sizes.reference, "read_output", { run_id: reference_run_id, path }) : null];
  });
  const options = data.options && typeof data.options === "object" ? data.options : {};
  const initial = Object.fromEntries(OPTIONS.filter(key => ["string", "number"].includes(typeof options[key])).map(key => [key, options[key]]));
  if (layout) Object.assign(initial, /[;{]/.test(layout) ? { struct: layout, lens: "records" } : { layout });
  return <BinaryReport first={sources[0]} second={sources[1]} path={text(path)} labels={labels} initial={initial} height={height}/>;
}
