// @ts-check
// Linux <=> Windows paths, with the path mappings from /api/v1/config (via setPathMappings).
// Each entry is [windows_prefix, linux_prefix], e.g. ["\\\\netapp\\algo", "/algo"]
// Kept apart from the rest so that small pages (e.g. the file browser) can use it without the app's dependencies.

/** @import { ExportDestination, Run, SiteConfig } from "../api/types" */

/** @type {Array<[string, string]>} */
let _path_mappings = [];

/** @type {(mappings: Array<[string, string]> | null | undefined) => void} */
const setPathMappings = (mappings) => {
  _path_mappings = mappings || [];
};

const hasPathMappings = () => _path_mappings.length > 0

// Whether people open the server's folders from their machines (/api/v1/config's storage.shared_paths). Without it, a
// server's path means nothing to them: offer links, never paths to copy or folders to export to. Components read it
// with useSharedPaths() (hooks/server.js); pages that keep the config in their state (the file browser) pass it here.
/** @type {(config: Partial<SiteConfig> | null | undefined) => boolean} */
const sharesPaths = config => config?.storage?.shared_paths !== false

// Whether the server reads folders that runs read: the storage it shares with them, or folders of data its admins
// added (/api/v1/config's storage.data_folders). Without either it reads no input but those in buckets
/** @type {(config: Partial<SiteConfig> | null | undefined) => boolean} */
const readsFolders = config => sharesPaths(config) || config?.storage?.data_folders === true

// Where people can export runs' files (/api/v1/config's exports.destinations: backend/backend/export_destinations):
// "folder", "zip", "bucket", "agent". Servers from before it answer nothing: what servers offer by default, folders
// where people open the server's folders, else zips. Components read it with useExportDestinations() (hooks/server.js)
/** @type {(config: Partial<SiteConfig> | null | undefined) => ExportDestination[]} */
const exportDestinations = config => config?.exports?.destinations ?? (sharesPaths(config) ? ['folder'] : ['zip'])

// "/algo/a b" => "\\netapp\algo\a b"
/** @type {(path: string) => string} */
const path_to_windows = path => {
  // names of files in buckets (s3://bucket/key) are the same everywhere
  if (/^[a-z][a-z0-9+.-]*:\/\//i.test(path)) return path
  for (const [windows_prefix, linux_prefix] of _path_mappings) {
    if (path.startsWith(linux_prefix)) {
      // Convert backslashes in windows_prefix to forward slashes for matching,
      // then convert everything to backslashes at the end
      const win = windows_prefix.replace(/\\/g, '/')
      return (win + path.slice(linux_prefix.length)).replace(/\//g, '\\')
    }
  }
  return path.replace(/\//g, '\\')
}

// For URLs of files, e.g. "/s/algo/a%20b" => "\\netapp\algo\a b", and for the server's paths, which aren't encoded
/** @type {<T extends string | null | undefined>(path: T) => string | T} */
const linux_to_windows = path => {
  if (path === undefined || path === null)
    return path
  return path_to_windows(path.startsWith('/s/') ? decodeURIComponent(path.slice('/s'.length)) : path)
}

// "\\netapp\algo\x" or "//netapp/algo/x" => "/algo/x", null if no mapping applies
/** @type {(path: string) => string | null} */
const windows_to_linux = path => {
  const normalized = path.replace(/\\/g, '/')
  for (const [windows_prefix, linux_prefix] of _path_mappings) {
    const win = windows_prefix.replace(/\\/g, '/').replace(/\/+$/, '')
    const rest = normalized.slice(win.length)
    if (normalized.toLowerCase().startsWith(win.toLowerCase()) && (rest === '' || rest.startsWith('/')))
      return (linux_prefix.replace(/\/+$/, '') + rest) || '/'
  }
  return null
}

// A path as people paste it: without the spaces and quotes around it (Explorer's "Copy as path" adds quotes).
// Like qaboard/compat.py pasted_path, that the server applies too
/** @type {(text: string | null | undefined) => string} */
const pasted_path = text => {
  let path = (text ?? '').trim()
  while (path.length >= 2 && path[0] === path.at(-1) && `"'`.includes(path[0]))
    path = path.slice(1, -1).trim()
  return path
}

// A drive letter, a share (\\server\share or //server/share), or backslashes. Like qaboard/compat.py is_windows_path
/** @type {(path: string) => boolean} */
const is_windows_path = path => /^(?:[A-Za-z]:(?:[\\/]|$)|\\\\|\/\/(?!\/))/.test(path) || path.includes('\\')

// The shares and drives of the path mappings, as Windows users write them: what Windows paths must start with
const windows_roots = () => [...new Set(_path_mappings.map(([windows_prefix]) => windows_prefix.replace(/\//g, '\\').replace(/\\+$/, '')))]

// Whether the person is likely on Windows: show them the Windows path first
const likely_windows = () => /^win/i.test(/** @type {Navigator & { userAgentData?: { platform?: string } }} */ (globalThis.navigator)?.userAgentData?.platform ?? globalThis.navigator?.platform ?? '')

// The URL of a file in a folder served under /s/, whose URL (a run's output_dir_url...) comes from the server, encoded.
// `path` is the file's name, as the manifest or qaboard.yaml write it: its %, # and ? are its own, and mean something else
// in a URL. undefined without a folder or a name. Every URL of a run's file is made here (src/__tests__/fileUrls.test.jsx).
/** @type {(dir_url: string | null | undefined, path: string | null | undefined) => string | undefined} */
const file_url = (dir_url, path) => dir_url && path ? `${dir_url}/${path.split('/').map(encodeURIComponent).join('/')}` : undefined
/** @type {(output: Pick<Run, "output_dir_url"> | null | undefined, path: string | null | undefined) => string | undefined} */
const run_file_url = (output, path) => file_url(output?.output_dir_url, path)

// Links to folders under /s/ end with "/": they open the file browser even when the folder doesn't exist (yet),
// e.g. for runs that failed or didn't start, instead of nginx's 404 page. And nginx doesn't need to redirect.
/** @type {<T extends string | null | undefined>(url: T) => string | T} */
const folder_url = url => !url || url.endsWith('/') ? url : `${url}/`

// "/s/algo/a%20b/" => "https://qaboard.example.com/s/algo/a%20b/": what people share instead of a path, where they don't
// open the server's folders. folder_link: a folder's, ending with "/" (folder_url)
/** @type {(url: string) => string} */
const absolute_link = url => new URL(url, window.location.origin).href
/** @type {(url: string) => string} */
const folder_link = url => absolute_link(folder_url(url))

// Inputs in a bucket the project connected for them (database "s3://bucket/folder"): the server names them by a path
// under this root, where no file is, and serves them under /s/ like the others. Like the backend's
// bucket_inputs.virtual_path (backend/backend/bucket_inputs.py): change them together.
const BUCKET_INPUTS_ROOT = '/qaboard-bucket-inputs'
/**
 * @param {unknown} database
 * @returns {database is string}
 */
const is_bucket_url = database => typeof database === 'string' && database.startsWith('s3://')
/** @type {(database: string, path: string) => string} */
const join_input = (database, path) => `${String(database).replace(/\/+$/, '')}/${String(path).replace(/^\/+/, '')}`
// Whether one of the project's buckets of inputs (their URLs, /api/v1/input-buckets) reaches an input
/** @type {(database: string | null | undefined, path: string, buckets: string[] | null | undefined) => boolean} */
const in_input_buckets = (database, path, buckets) => is_bucket_url(database)
  && (buckets ?? []).some(url => `${join_input(database, path)}/`.startsWith(url.endsWith('/') ? url : `${url}/`))
// The path of an input's file on the server, as /s/ serves it: null when the server doesn't read it (in the project's
// repository, or in a bucket that isn't connected for inputs). `buckets`: the project's buckets of inputs
/** @type {(database: string | null | undefined, path: string | null | undefined, buckets?: string[] | null) => string | null} */
const input_file_path = (database, path, buckets) => {
  database = String(database ?? ''); path = String(path ?? '')
  if (!path) return null
  if (database.startsWith('/')) return join_input(database, path)
  if (in_input_buckets(database, path, buckets)) return `${BUCKET_INPUTS_ROOT}/${join_input(database, path).slice('s3://'.length)}`
  return null
}

export { is_bucket_url, in_input_buckets, input_file_path, readsFolders }
export { setPathMappings, hasPathMappings, sharesPaths, exportDestinations, pasted_path, is_windows_path, windows_roots, likely_windows, path_to_windows, linux_to_windows, windows_to_linux, file_url, run_file_url, folder_url, absolute_link, folder_link }

const path_regex = /^(\\\\[^\\]+)(\\[^\\]+)/;
/** @type {(path: string) => string | null} */
export const extract_drive_and_folder = path => {
  // e.g. "\\netapp\folder\subfolder" => "\\netapp\folder"
  //
  // we currently assume windows-flavoured paths with backslashes 
  // path = path.replace(/\//g, '\\');
  const match = path.match(path_regex);
  if (match) {
    return match[1] + match[2];
  }
  return null
}

/** @type {(path1: string | null | undefined, path2: string | null | undefined) => '' | boolean | null} */
export const are_on_same_filesystem = (path1, path2) => {
  if (!path1 || !path2) return false;
  // path2 = path2.replace(/\//g, '\\');
  const drive_folder_1 = extract_drive_and_folder(path1);
  const drive_folder_2 = extract_drive_and_folder(path2);
  return drive_folder_1 && drive_folder_2 && drive_folder_1 === drive_folder_2;
}
