// Runs about a region of their input whose code never read which one: `qa` says it when the run ends (data.region_not_read,
// qaboard/region_use.py), and nothing once it reads it. Their numbers are the whole input's, under the region's name.
import { Intent, Tag, Tooltip } from "@blueprintjs/core";

export const region_not_read = output => !output?.is_pending && output?.data?.region_not_read === true;

export const ReadTheRegion = () => <>
  The code never read which region: in <code>run()</code>, keep only <code>context.input_region</code> of the input, then run again.
</>;

// In the run's card. For the batch: messages.jsx
export const RegionNotReadTag = ({ output, style }) => region_not_read(output)
  ? <Tooltip placement="bottom" hoverOpenDelay={300} content={<div style={{ maxWidth: 360 }}>
      This run is about a region of its input, but its results are the whole input's. <ReadTheRegion/>
    </div>}>
      <Tag minimal icon="warning-sign" intent={Intent.WARNING} style={style}>on the whole input</Tag>
    </Tooltip>
  : null;
