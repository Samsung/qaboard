// Files named .raw are cameras' images, or SPICE simulators' signals: their first bytes say which. `other` is what shows
// the images, as it did before.
import { useQuery } from "@tanstack/react-query";

import { http } from "../api/http";
import { fileQuery } from "../api/queries";
import { loadable } from "../utils/loadable";
import { is_running } from "../runStatus";
import { ViewerLoading } from "./ViewerStates";
import { is_spice } from "./signals/spice";

const SignalsViewer = loadable(() => import('./signals-viewer'), { fallback: () => <ViewerLoading height={300}/> });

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
  const url = output_new?.output_dir_url && path ? `${output_new.output_dir_url}/${path}` : undefined;
  const { data, isLoading } = useQuery(isSpiceQuery(url, { is_running: is_running(output_new) }));
  if (isLoading) return <ViewerLoading height={style?.height}/>;
  return data ? <SignalsViewer {...props} format="spice"/> : other;
};

export default RawViewer;
