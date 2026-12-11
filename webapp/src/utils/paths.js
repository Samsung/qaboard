// Linux <=> Windows paths, with the path mappings from /api/v1/config (via setPathMappings).
// Each entry is [windows_prefix, linux_prefix], e.g. ["\\\\netapp\\algo", "/algo"]
// Kept apart from utils.js so that small pages (e.g. the file browser) can use it without utils.js's dependencies.

let _path_mappings = [];

const setPathMappings = (mappings) => {
  _path_mappings = mappings || [];
};

const hasPathMappings = () => _path_mappings.length > 0

// Whether people open the server's folders from their machines (/api/v1/config's storage.shared_paths). Without it, a
// server's path means nothing to them: offer links, never paths to copy or folders to export to. Components read it
// with useSharedPaths() (hooks.js); pages that keep the config in their state (the file browser) pass it here.
const sharesPaths = config => config?.storage?.shared_paths !== false

// Where people can export runs' files (/api/v1/config's exports.destinations: backend/backend/export_destinations):
// "folder", "zip", "bucket", "agent". Servers from before it answer nothing: what servers offer by default, folders
// where people open the server's folders, else zips. Components read it with useExportDestinations() (hooks.js)
const exportDestinations = config => config?.exports?.destinations ?? (sharesPaths(config) ? ['folder'] : ['zip'])

// "/algo/a b" => "\\netapp\algo\a b"
const path_to_windows = path => {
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

// For URLs of files, e.g. "/s/algo/a%20b" => "\\netapp\algo\a b"
const linux_to_windows = path => {
  if (path === undefined || path === null)
    return path
  return path_to_windows(decodeURI(path).replace(/\/s\//, '/'))
}

// "\\netapp\algo\x" or "//netapp/algo/x" => "/algo/x", null if no mapping applies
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
const pasted_path = text => {
  let path = (text ?? '').trim()
  while (path.length >= 2 && path[0] === path.at(-1) && `"'`.includes(path[0]))
    path = path.slice(1, -1).trim()
  return path
}

// A drive letter, a share (\\server\share or //server/share), or backslashes. Like qaboard/compat.py is_windows_path
const is_windows_path = path => /^(?:[A-Za-z]:(?:[\\/]|$)|\\\\|\/\/(?!\/))/.test(path) || path.includes('\\')

// The shares and drives of the path mappings, as Windows users write them: what Windows paths must start with
const windows_roots = () => [...new Set(_path_mappings.map(([windows_prefix]) => windows_prefix.replace(/\//g, '\\').replace(/\\+$/, '')))]

// Whether the person is likely on Windows: show them the Windows path first
const likely_windows = () => /^win/i.test(globalThis.navigator?.userAgentData?.platform ?? globalThis.navigator?.platform ?? '')

// Links to folders under /s/ end with "/": they open the file browser even when the folder doesn't exist (yet),
// e.g. for runs that failed or didn't start, instead of nginx's 404 page. And nginx doesn't need to redirect.
const folder_url = url => !url || url.endsWith('/') ? url : `${url}/`

// "/s/algo/a%20b/" => "https://qaboard.example.com/s/algo/a%20b/": what people share instead of a path, where they don't
// open the server's folders. folder_link: a folder's, ending with "/" (folder_url)
const absolute_link = url => new URL(url, window.location.origin).href
const folder_link = url => absolute_link(folder_url(url))

export { setPathMappings, hasPathMappings, sharesPaths, exportDestinations, pasted_path, is_windows_path, windows_roots, likely_windows, path_to_windows, linux_to_windows, windows_to_linux, folder_url, absolute_link, folder_link }
