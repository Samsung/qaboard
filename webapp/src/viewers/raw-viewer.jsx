// Files named .raw are cameras' images, or SPICE simulators' signals: their first bytes say which. `other`, the image viewer, shows
// the images when the site has an image server that reads them. Else the browser does: the numbers of a matrix, without a header
// (binary-viewer.jsx). People can switch.
import { useState } from "react";
import { Button } from "@blueprintjs/core";
import { useQuery } from "@tanstack/react-query";

import { http } from "../api/http";
import { fileQuery } from "../api/queries";
import { loadable } from "../utils/loadable";
import { is_running } from "../runs/runStatus";
import { run_file_url } from "../utils/paths";
import { ViewerLoading } from "./ViewerStates";
import { useSiteConfig } from "../hooks/server";
import { is_spice } from "./signals/spice";

const SignalsViewer = loadable(() => import('./signals-viewer'), { fallback: () => <ViewerLoading height={300}/> });

const BinaryViewer = loadable(() => import('./binary-viewer'), { fallback: () => <ViewerLoading height={300}/> });

// We read the first bytes and stop: images can have 100 MB
const isSpiceQuery = (url, options) => ({
  queryKey: ['file', url, 'is-spice'],
  queryFn: async ({ signal }) => {
    const { data: body } = await http.get(url, { signal, responseType: 'stream' });
    const reader = body?.getReader();
    const { value } = await reader?.read() ?? {};
    reader?.cancel().catch(() => {});
    return !!value && is_spice(value);
  },
  enabled: !!url,
  staleTime: fileQuery(url, options).staleTime,
  retry: false,
});

const RawViewer = ({ other, ...props }) => {
  const { output_new, path, style } = props;
  const { image_servers } = useSiteConfig();
  const served = Object.keys(image_servers ?? {}).some(extensions => extensions.split(',').includes('raw'));
  const [chosen, setChosen] = useState(null);
  const as_image = chosen ?? served;
  const url = run_file_url(output_new, path);
  const { data, isLoading } = useQuery(isSpiceQuery(url, { is_running: is_running(output_new) }));
  if (isLoading) return <ViewerLoading height={style?.height}/>;
  if (data) return <SignalsViewer {...props} format="spice"/>;
  return <>
    <Button size="small" variant="minimal" icon={as_image ? 'numerical' : 'media'} text={as_image ? 'Show its numbers and bytes' : 'Show with the image server'} onClick={() => setChosen(!as_image)}/>
    {as_image ? other : <BinaryViewer {...props}/>}
  </>;
};

export default RawViewer;
