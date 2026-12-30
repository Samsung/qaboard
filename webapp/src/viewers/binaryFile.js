// Runs' files for the viewer of binary files (binary/): read by ranges, from wherever they are (the server's storage, or
// the project's bucket: nginx sends both). Files can have gigabytes, nothing is downloaded whole without people asking.
import { http } from "../api/http";
import { fileQuery } from "../api/queries";
import { AUTOMATIC, HEAD, bytes_source, ranged_source } from "./binary/source";

// The body until it has `most` bytes: { bytes, more }. Then we stop: a server that ignores ranges sends the file whole
const read_body = async (body, most, on_progress) => {
  const reader = body.getReader();
  const chunks = [];
  let length = 0, more = false;
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    chunks.push(value);
    length += value.length;
    on_progress?.(length);
    if (length > most) {
      more = true;
      reader.cancel().catch(() => {});
      break;
    }
  }
  const bytes = new Uint8Array(length);
  let at = 0;
  for (const chunk of chunks) {
    bytes.set(chunk, at);
    at += chunk.length;
  }
  return { bytes, more };
};

const get = (url, range, signal) => http.get(url, { signal, responseType: 'stream', ...(range ? { headers: { Range: `bytes=${range[0]}-${range[1] - 1}` } } : {}) });

/**
 * Opens a file: its source (binary/source.js), after a first request for its start.
 * If the server doesn't send parts of files and it's large: { whole_only: true, size, download(on_progress) => a source }
 */
export const open_binary = async (url, { signal, size: listed } = {}) => {
  let answer;
  try {
    answer = await get(url, [0, HEAD], signal);
  } catch (error) {
    // no byte to send: the file is empty
    if (error?.response?.status === 416) return bytes_source(new Uint8Array(0));
    throw error;
  }
  const whole = async (on_progress, stop) => (await read_body((await get(url, null, stop)).data, Infinity, on_progress)).bytes;
  if (answer.status !== 206) {
    const { bytes, more } = await read_body(answer.data, AUTOMATIC);
    if (!more) return bytes_source(bytes);
    const size = Number(answer.headers.get('Content-Length')) || listed || null;
    return { whole_only: true, size, download: async on_progress => bytes_source(await whole(on_progress)) };
  }
  const { bytes: start } = await read_body(answer.data, Infinity);
  const size = Number(/\/(\d+)$/.exec(answer.headers.get('Content-Range') ?? '')?.[1]) || listed;
  if (!size || size <= start.length) return bytes_source(start);
  return ranged_source({
    size, start,
    fetch_range: async (from, to, stop) => {
      const { data, status } = await get(url, [from, to], stop);
      if (status !== 206) {
        data?.cancel().catch(() => {});
        throw new Error('The server stopped sending parts of the file');
      }
      return (await read_body(data, Infinity)).bytes;
    },
    fetch_whole: whole,
  });
};

export const binaryQuery = (url, { is_running, size } = {}) => ({
  // a run that writes the file: what we read of its former content is worth nothing
  queryKey: ['file', url, 'binary', ...(is_running ? [size] : [])],
  queryFn: ({ signal }) => open_binary(url, { signal, size }),
  enabled: !!url,
  staleTime: is_running ? 0 : fileQuery(url).staleTime,
  // it holds the bytes
  gcTime: 30_000,
  structuralSharing: false,
  refetchOnWindowFocus: false,
});
