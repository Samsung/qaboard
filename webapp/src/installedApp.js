// QA-Board installed on a phone or a tablet ("Add to Home Screen"): links that open a new tab leave the app there, for a
// browser window over it. Runs' files and folders, served by the same server, open in the app instead: Back returns to
// the results. The other links keep their new tab, e.g. the docs, opened from forms people haven't sent.
// Shared by the app and the file browser (files/index.jsx): no dependencies.

export const is_installed_on_touch = () =>
  // navigator.standalone: iOS
  (window.navigator.standalone === true || !!window.matchMedia?.('(display-mode: standalone)').matches)
  // on computers, the app's windows are side by side, as its users expect
  && !!window.matchMedia?.('(pointer: coarse)').matches

// The address to open in the app rather than in a new tab, if any
export const same_window_url = (event, location = window.location) => {
  if (event.defaultPrevented || event.button || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return null
  const link = event.target.closest?.('a[target="_blank"][href]')
  if (!link || link.hasAttribute('download')) return null
  const url = new URL(link.href, location.href)
  if (url.origin !== location.origin) return null
  // files (/s/), and from the file browser, the run's results
  const from_files = location.pathname.startsWith('/s/') && !url.pathname.startsWith('/docs/')
  return url.pathname.startsWith('/s/') || from_files ? url.href : null
}

export const open_files_in_app = ({ navigate = url => window.location.assign(url) } = {}) => {
  // on the document: after the page's own handlers, which may have dealt with the click
  const onClick = event => {
    if (!is_installed_on_touch()) return
    const url = same_window_url(event)
    if (!url) return
    event.preventDefault()
    navigate(url)
  }
  document.addEventListener('click', onClick)
  return () => document.removeEventListener('click', onClick)
}
