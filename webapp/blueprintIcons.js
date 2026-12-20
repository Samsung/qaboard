// Blueprint's icons, shipped with the code that names them, so they show on the first paint.
// Blueprint draws an icon from its SVG paths. By default it loads them when an icon first renders: all 16px icons in
// one chunk (~100 kB gzip) and, for icons of 20px or more (NonIdealState...), all 20px icons (~100 kB more), and shows
// nothing until they arrive. Instead, each module of the app that names icons imports their paths (both sizes: Blueprint
// picks one by the size it draws), registered when the module runs, before it renders: an icon comes in the same chunk
// as the code that shows it.
// A module names an icon when it has a string literal that is an icon's name ('add', "cross", `tick`) or IconNames.X,
// wherever it is (icon="add", { icon: 'add' }, a helper's map, a ternary): a new icon can't be missed. Strings that
// aren't meant as icons match too ('function' of typeof, 'search'...): they bring a few hundred bytes each.
// Names that come from data (qaboard.yaml's integrations and views, the server's settings...) aren't known when we
// build: the loader that replaces Blueprint's imports them one by one, the first time they show (a few ms later).
// With `npm start`, Vite pre-bundles Blueprint with its own loader: those come with all the others of their size.
import fs from 'node:fs'
import path from 'node:path'

// Where the paths are, from webapp/ (Vite's root)
const GENERATED = 'node_modules/@blueprintjs/icons/lib/esm/generated'
const ROOT = import.meta.dirname
// The module of an icon's paths: a file, not a package's module (`npm start` would pre-bundle each one)
const paths_file = (size, name) => path.join(ROOT, GENERATED, `${size}px/paths/${name}.js`)

const ICON = 'virtual:blueprint-icon/'
const REGISTRY = 'virtual:blueprint-icons'
const LOADER = '\0blueprint-icons-loader'

// The names of Blueprint's icons
export const icon_names = () => new Set(fs.readdirSync(path.join(ROOT, GENERATED, '16px/paths'))
  .filter(f => f.endsWith('.js') && f !== 'index.js').map(f => f.slice(0, -3)))

const STRINGS = /(['"`])([a-z0-9]+(?:-[a-z0-9]+)*)\1/g
const ICON_NAMES = /\bIconNames\.([A-Z0-9_]+)\b/g
/** The icons a module's code names, sorted */
export const named_icons = (code, names) => {
  const found = new Set()
  for (const [, , name] of code.matchAll(STRINGS))
    if (names.has(name)) found.add(name)
  for (const [, constant] of code.matchAll(ICON_NAMES)) {
    const name = constant.toLowerCase().replaceAll('_', '-')
    if (names.has(name)) found.add(name)
  }
  return [...found].sort()
}

// Registers icons' paths: Blueprint's <Icon> asks for them when it first renders (Icons.getPaths), and loads those it
// doesn't have yet (Icons.load), which renders them later
const registry = `
import { Icons } from "@blueprintjs/icons";
const registered = { 16: new Map(), 20: new Map() };
export const register = (name, paths16, paths20) => {
  if (paths16) registered[16].set(name, paths16);
  if (paths20) registered[20].set(name, paths20);
};
const getPaths = Icons.getPaths;
Icons.getPaths = function (icon, size) { return registered[size < 20 ? 16 : 20].get(icon) ?? getPaths.call(this, icon, size) };
`

const icon_module = name => `
import { register } from "${REGISTRY}";
import paths16 from ${JSON.stringify(paths_file(16, name))};
import paths20 from ${JSON.stringify(paths_file(20, name))};
register(${JSON.stringify(name)}, paths16, paths20);
`

/** Code that registers icons' 16px paths, written in it: for modules made when we build (the release notes) */
export const inline_icons = names => {
  const paths = names.map(name => [name, read_paths(paths_file(16, name))]).filter(([, p]) => p)
  if (!paths.length) return ''
  return `import { register } from "${REGISTRY}";\n${paths.map(([name, p]) => `register(${JSON.stringify(name)}, ${JSON.stringify(p)});`).join('\n')}\n`
}
// The paths in a module of Blueprint: `export default ["M10.99 6.99h-2v...", ...];`
const read_paths = file => {
  try {
    return JSON.parse(/^export default (\[.*\]);$/m.exec(fs.readFileSync(file, 'utf-8'))[1])
  } catch {
    return undefined
  }
}

// In place of Blueprint's loaders, for the icons nobody registered: one chunk per icon
const loader = fallback => `
const modules = {
  16: ${fallback ? `import.meta.glob("/${GENERATED}/16px/paths/*.js", { import: "default" })` : '{}'},
  20: ${fallback ? `import.meta.glob("/${GENERATED}/20px/paths/*.js", { import: "default" })` : '{}'},
};
export const splitPathsBySizeLoader = async (name, size) => {
  const load = modules[size][\`/${GENERATED}/\${size}px/paths/\${name}.js\`];
  return load ? load() : [];
};
export const allPathsLoader = splitPathsBySizeLoader;
`

/**
 * @param {object} options
 * @param {(id: string) => boolean} options.include the modules whose icons are registered
 * @param {boolean} [options.fallback] import the icons no module names when they show. Without, they don't show: for
 *   the app of `qa mcp`, one file that can't load anything.
 */
export const blueprintIcons = ({ include, fallback = true }) => {
  const names = icon_names()
  return {
    name: 'qaboard-blueprint-icons',
    enforce: 'pre',
    resolveId(id, importer) {
      if (id.startsWith(ICON) || id === REGISTRY) return '\0' + id
      if (/paths-loaders\/(splitPathsBySize|allPaths)Loader(\.js)?$/.test(id) && importer?.includes('@blueprintjs/icons')) return LOADER
    },
    load(id) {
      if (id === '\0' + REGISTRY) return registry
      if (id === LOADER) return loader(fallback)
      if (id.startsWith('\0' + ICON)) return icon_module(id.slice(1 + ICON.length))
    },
    transform(code, id) {
      if (id.includes('/node_modules/') || !include(id)) return
      const icons = named_icons(code, names)
      if (!icons.length) return
      // at the end, so that the code's lines don't move: imports run before the module's code wherever they are
      return { code: `${code}\n${icons.map(name => `import "${ICON}${name}";`).join('\n')}\n`, map: null }
    },
  }
}
