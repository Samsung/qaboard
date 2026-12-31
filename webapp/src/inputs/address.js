// The address of an opened input, on the Inputs page and a collection's: people see in it which input it is.
//   ?input=night/street.png            its path in its database
//   &in=/data/street                   its database, when the project has this path in several (not `database`: the page's filter)
//   &region=2000,1000,800,800          a collection's page: the member about this region (x,y,w,h in the input's pixels),
//   &region=12.4-15s                   or about some time of it (region_text)
//   ?input=12, ?input=abcdefgh234567xy the ids of older links: they work forever, and the page then writes the path
// Never wrong about which is which: what looks like an id is an id. A path that does ("0042"), an empty one, or one that
// starts with "./" is written with "./" before it, which reading takes off.
// Every link to an input is made with input_address. Who opens them: opened.jsx.
import { inputs_path, region_text } from "./api";
import { is_ref, ref } from "../publicIds";

const written = path => path === '' || path.startsWith('./') || is_ref(path) ? `./${path}` : path;
const read = text => text.startsWith('./') ? text.slice(2) : text;

// {input, in, region}: the URL's keys, '' for those to leave out.
// `same_path`: the project's other inputs with this path, [{database}] (GET /inputs/<id> says them). When it's not known, the
// address says the database: it's never wrong, only longer, and the page shortens it.
export const input_address = (input, same_path) => {
  const region = input?.region ? region_text(input.region) : '';
  const id = { input: String(ref(input) ?? ''), in: '', region };
  // two inputs can even have the same database and path (projects of namespaces that don't share theirs): their id tells
  if (typeof input?.path !== 'string' || same_path?.some(other => other.database === input.database)) return id;
  if (same_path?.length === 0) return { ...id, input: written(input.path) };
  return typeof input.database === 'string' ? { input: written(input.path), in: written(input.database), region } : id;
};

// What a page's query names: {id}, or {path, database} (undefined: not said), with the `region`; null without any
export const parse_address = query => {
  const text = key => typeof query?.[key] === 'string' ? query[key] : '';
  if (!text('input')) return null;
  const region = text('region');
  if (is_ref(text('input'))) return { id: text('input'), region };
  return { path: read(text('input')), database: text('in') ? read(text('in')) : undefined, region };
};

export const no_input = { input: '', in: '', region: '' };

export const input_link = (project, input, same_path) => inputs_path(project, input_address(input, same_path));
