// .tif files are images, or numbers: elevations, satellites' reflectances, the float arrays code saves. The header says
// which (fields/tiff_kind.js): we read it, then the fields' viewer shows the numbers, and `other`, the image viewer, the rest as
// before. People can switch.
import { useState } from "react";
import { Button } from "@blueprintjs/core";
import { useQuery } from "@tanstack/react-query";

import { http } from "../api/http";
import { fileQuery } from "../api/queries";
import { loadable } from "../utils/loadable";
import { is_running } from "../runStatus";
import { ViewerLoading } from "./ViewerStates";
import { HEADER_BYTES, is_tiff_field } from "./fields/tiff_kind";

const FieldViewer = loadable(() => import('./fields/FieldViewer'), { fallback: () => <ViewerLoading height={300}/> });

// A few bytes, then we stop: images can have 100 MB
const read_bytes = async (url, from, signal) => {
  const { data: body, status } = await http.get(url, { signal, responseType: 'stream', headers: { Range: `bytes=${from}-${from + HEADER_BYTES - 1}` } });
  // a server that doesn't send parts sends the file from its start
  if (from && status !== 206) return null;
  const reader = body?.getReader();
  const chunks = [];
  let length = 0;
  while (reader && length < HEADER_BYTES) {
    const { value, done } = await reader.read();
    if (done) break;
    chunks.push(value);
    length += value.length;
  }
  reader?.cancel().catch(() => {});
  const bytes = new Uint8Array(length);
  let at = 0;
  for (const chunk of chunks) {
    bytes.set(chunk, at);
    at += chunk.length;
  }
  return bytes;
};
const isFieldQuery = (url, options) => ({
  queryKey: ['file', url, 'is-field'],
  queryFn: async ({ signal }) => {
    const header = await read_bytes(url, 0, signal);
    const is_field = is_tiff_field(header);
    if (typeof is_field === 'boolean') return is_field;
    const directory = await read_bytes(url, is_field.offset, signal);
    return !!directory && is_tiff_field(directory, is_field.offset, header) === true;
  },
  enabled: !!url,
  staleTime: fileQuery(url, options).staleTime,
  retry: false,
});

const TiffViewer = ({ other, ...props }) => {
  const { output_new, path, style } = props;
  const [as_image, setAsImage] = useState(false);
  const url = output_new?.output_dir_url && path ? `${output_new.output_dir_url}/${path.split('/').map(encodeURIComponent).join('/')}` : undefined;
  const { data, isLoading } = useQuery(isFieldQuery(url, { is_running: is_running(output_new) }));
  if (isLoading) return <ViewerLoading height={style?.height}/>;
  if (!data) return other;
  return <>
    <Button size="small" variant="minimal" icon={as_image ? 'heat-grid' : 'media'} text={as_image ? 'Show as numbers' : 'Show as image'} onClick={() => setAsImage(!as_image)}/>
    {as_image ? other : <FieldViewer {...props}/>}
  </>;
};

export default TiffViewer;
