import { open_files_in_app } from '../installedApp'

const files = '/s/mnt/qaboard/project/output/'
let stop, navigate

const install = ({ standalone = true, coarse = true } = {}) => {
  window.matchMedia = query => ({ matches: query.includes('standalone') ? standalone : query.includes('coarse') ? coarse : false })
  navigate = vi.fn()
  stop = open_files_in_app({ navigate })
}
const click = (attributes, init) => {
  const link = document.createElement('a')
  Object.entries({ target: '_blank', ...attributes }).forEach(([name, value]) => link.setAttribute(name, value))
  const child = link.appendChild(document.createElement('span'))
  document.body.appendChild(link)
  const event = new MouseEvent('click', { bubbles: true, cancelable: true, ...init })
  // jsdom can't navigate
  window.addEventListener('click', e => e.preventDefault(), { once: true })
  child.dispatchEvent(event)
  return navigate.mock.calls.at(-1)?.[0]
}
const matchMedia = window.matchMedia
afterEach(() => {
  stop()
  window.matchMedia = matchMedia
  document.body.replaceChildren()
  window.history.replaceState(null, '', '/')
})

it("opens runs' files in the installed app, on phones", () => {
  install()
  expect(click({ href: files })).toBe(`${window.location.origin}${files}`)
})

it('keeps the new tab of the other links', () => {
  install()
  click({ href: '/docs/' })
  click({ href: '/project/commit/abc' })
  click({ href: `https://elsewhere.example.com${files}` })
  click({ href: `${files}a.png`, download: 'a.png' })
  click({ href: files }, { ctrlKey: true })
  expect(navigate).not.toHaveBeenCalled()
})

it("goes back to the run's results from its files", () => {
  install()
  window.history.replaceState(null, '', files)
  expect(click({ href: '/project/commit/abc' })).toBe(`${window.location.origin}/project/commit/abc`)
  navigate.mockClear()
  click({ href: '/docs/user-guide/files' })
  expect(navigate).not.toHaveBeenCalled()
})

it("doesn't change browsers, nor the app installed on a computer", () => {
  install({ standalone: false })
  click({ href: files })
  expect(navigate).not.toHaveBeenCalled()
  stop()
  install({ coarse: false })
  click({ href: files })
  expect(navigate).not.toHaveBeenCalled()
})
