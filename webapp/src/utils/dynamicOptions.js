// @ts-check
import { parse, compile } from 'path-to-regexp';
import { matchPath } from "../routing/router";

// Adapted from
// https://github.com/ReactTraining/react-router/blob/82ce94c3b4e74f71018d104df6dc999801fa9ab2/packages/react-router/modules/matchPath.js
/** @type {Record<string, (params?: any) => string>} */
const cache = {};
const cacheLimit = 10000;
let cacheCount = 0;
/** @param {string} path */
function compilePath(path) {
  if (cache[path]) return cache[path];
  const regexp = compile(path);
  if (cacheCount < cacheLimit) {
    cache[path] = regexp;
    cacheCount++;
  }
  return regexp;
}

// Extract meaningful context from path for unnamed groups
/** @param {string | undefined} path */
function extractPathContext(path) {
  if (!path) return null;
  
  // For paths like ":frame/output.jpg" or "(.*)/debug.jpg"
  // Try to identify what the capturing group represents
  
  if (path.includes(':frame')) return 'frame';
  if (path.includes(':step')) return 'step';
  if (path.includes(':iteration')) return 'iteration';
  if (path.includes(':number')) return 'number';
  
  // For regex patterns like "(.*\.jpg)" or "(debug_.*)"
  // match the escaped dot (.*\.jpg) and the plain one (.*.jpg)
  if (path.includes('.*\\.jpg') || path.includes('.*.jpg')) return 'jpg_files';
  if (path.includes('.*\\.png') || path.includes('.*.png')) return 'png_files';
  if (path.includes('debug_.*')) return 'debug_files';
  if (path.includes('.*')) return 'files';
  
  // Extract from the pattern itself - look for context around the group
  const beforePattern = path.split('(')[0] || '';
  const afterPattern = path.split(')')[1] || '';
  
  if (beforePattern.includes('/')) {
    const dir = beforePattern.split('/').pop();
    if (dir) return dir;
  }
  
  if (afterPattern.includes('.')) {
    const ext = afterPattern.split('.')[1];
    if (ext) return ext;
  }
  
  return null;
}

// Extract option parsing logic from OutputCard.js
/**
 * A visualization of qaboard.yaml's outputs.visualizations. Without a path: a viewer of the whole run
 * @typedef {{ name?: string, path?: string, display?: "single" | "all" | "viewer" | string, [key: string]: any }} View
 * An option of the views' paths, ":frame" in ":frame/output.jpg"
 * @typedef {{ name: string, views: Array<string | undefined>, paths: string[], unnamed_group?: number, [token: string]: any }} PathOption
 * With its values in the manifest (configureOption): a slider when they are integers in a row
 * @typedef {PathOption & {
 *   values: string[], type: "slider" | "select", defaultValue?: string,
 *   toRaw?: Record<number, string>, min?: number, max?: number, numericValues?: Set<number>,
 * }} Option
 * The values selected, by option
 * @typedef {Record<string, string[]>} SelectedOptions
 * @typedef {{ new?: Record<string, any> | null, reference?: Record<string, any> | null }} Manifests
 */

/** @type {(views: View[]) => { options: Record<string, PathOption>, parseErrors: Array<{ path: string, message: string }> }} */
export const parseVisualizationOptions = views => {
  /** @type {Record<string, PathOption>} */
  const options = {};
  /** @type {Array<{ path: string, message: string }>} */
  const parseErrors = [];
  
  views.forEach((view, idx) => {
    if (view.path === undefined) return;
    
    // a token of a path: a text, or an option, that we name when it has only a number
    /** @type {any[]} */
    let viewOptions;
    try {
      viewOptions = parse(view.path);
    } catch (error) {
      parseErrors.push({ path: view.path, message: /** @type {Error} */ (error).message });
      return;
    }
    
    viewOptions.forEach(token => {
      if (token.name === undefined) return; // static part
      
      if (Number.isInteger(token.name)) {
        // Unnamed groups get descriptive names based on their position in the path
        token.unnamed_group = token.name;
        
        // Extract the part of the path this group corresponds to
        const pathPart = extractPathContext(view.path);
        const viewIdentifier = view.name || pathPart || `view_${idx}`;
        const cleanPath = viewIdentifier.replace(/[^a-zA-Z0-9]/g, '_');
        
        // Only add group suffix if there are multiple groups in this view
        const groupCount = viewOptions.filter(t => Number.isInteger(t.name)).length;
        const suffix = groupCount > 1 ? `_group_${token.name}` : '';
        token.name = `${cleanPath}${suffix}`;
      }
      
      if (options[token.name] === undefined) {
        options[token.name] = /** @type {any} */ ({ views: [], paths: [] });
      }
      
      options[token.name] = { ...options[token.name], ...token };
      options[token.name].views.push(view.name);
      options[token.name].paths.push(/** @type {string} */ (view.path));
    });
  });
  
  return { options, parseErrors };
};

// "2" before "10"
/** @type {(a: string, b: string) => number} */
const by_value = (a, b) => a.localeCompare(b, undefined, { numeric: true });

// Calculate available values for an option based on manifest paths (optimized)
/** @type {(option: PathOption, manifestPaths: string[]) => string[]} */
export const calculateOptionValues = (option, manifestPaths) => {
  const values = new Set();
  
  manifestPaths.forEach(path => {
    option.paths.forEach(optionPath => {
      const match = matchPath(path, { path: optionPath });
      if (match === null || match === undefined) return;
      
      const name = option.unnamed_group !== undefined ? option.unnamed_group : option.name;
      if (match.params[name]) {
        values.add(match.params[name]);
      }
    });
  });
  
  return Array.from(values.values()).sort(by_value);
};

// Determine option type and configuration
/** @param {PathOption} option @param {string[]} values @returns {Option} */
export const configureOption = (option, values) => {
  const hasMultipleValues = values.length > 1;
  const allIsInteger = hasMultipleValues && values.length > 0 && values.every(v => Number.isInteger(Number(v)));
  const allNumbers = allIsInteger && values.every(v => !isNaN(parseFloat(v)));
  
  if (allIsInteger) {
    /** @type {Record<number, string>} */
    const toRaw = {};
    let min = Infinity;
    let max = -Infinity;
    const numericValues = new Set();
    
    values.forEach(v => {
      const vNum = parseFloat(v);
      if (vNum < min) min = vNum;
      if (vNum > max) max = vNum;
      toRaw[vNum] = v;
      numericValues.add(vNum);
    });
    
    const range = [...Array(max - min + 1).keys()].map(v => v + min);
    const sequential = range.every(idx => numericValues.has(idx));
    
    return {
      ...option,
      values,
      type: sequential ? 'slider' : 'select',
      toRaw,
      min,
      max,
      numericValues,
      defaultValue: toRaw[max]
    };
  } else {
    return {
      ...option,
      values,
      type: 'select',
      defaultValue: values[allNumbers ? values.length - 1 : 0]
    };
  }
};

// Generate paths for a view with selected options
/** @type {(view: View, selectedOptions: SelectedOptions, manifests: Manifests) => Array<string | undefined>} */
export const generateViewPaths = (view, selectedOptions, manifests) => {
  if (view.display === 'viewer' || view.path === undefined) {
    return [view.path];
  }
  
  const { options: viewOptions } = parseVisualizationOptions([view]);
  const relevantOptions = Object.values(viewOptions).filter(option => 
    option.views.includes(view.name)
  );
  
  if (view.display === undefined || view.display === 'single') {
    if (relevantOptions.length === 0) {
      return [view.path];
    }
    
    // Check if all required options have selected values
    const missingOptions = relevantOptions.some(option => 
      !selectedOptions[option.name] || selectedOptions[option.name].length === 0
    );
    
    if (missingOptions) {
      // For single display, fall back to first matching path only
      const manifestPaths = Object.keys(manifests.new || {});
      const matchingPaths = manifestPaths.filter(path => {
        try {
          const match = matchPath(path, { path: view.path });
          return match !== null && match !== undefined;
        } catch {
          return false;
        }
      });
      // Return only first match for single display
      return matchingPaths.length > 0 ? [matchingPaths[0]] : [];
    }
    
    const optionsSelected = relevantOptions.map(option => [
      option.unnamed_group !== undefined ? option.unnamed_group : option.name,
      selectedOptions[option.name][0]
    ]);
    
    try {
      const compiledPath = compilePath(view.path);
      return [compiledPath(Object.fromEntries(optionsSelected))];
    } catch (error) {
      console.warn('Failed to compile path:', view.path, error);
      return [];
    }
  } else if (view.display === 'all') {
    const manifestPaths = Object.keys(manifests.new || {});
    return manifestPaths.filter(path => matchPath(path, { path: view.path }));
  }
  
  return [];
};

// The options of all output cards, as one: what the controls panel shows.
// Runs often have different values (e.g. a different number of frames): we take them all,
// and each card shows the value closest to the one selected (see resolveOptionValue).
/** @type {(optionsList: Array<Record<string, Option>>) => Record<string, Option>} */
export const mergeOptions = optionsList => {
  /** @type {Record<string, PathOption & { all_values: Set<string> }>} */
  const merged = {};
  for (const options of optionsList) {
    for (const [name, option] of Object.entries(options)) {
      // what configureOption computes from the values is computed again
      const { values, type: _type, toRaw: _toRaw, min: _min, max: _max, numericValues: _numericValues, defaultValue: _defaultValue, ...rest } = option;
      merged[name] ??= { ...rest, views: [], paths: [], all_values: new Set() };
      const m = merged[name];
      for (const view of option.views ?? []) if (!m.views.includes(view)) m.views.push(view);
      for (const path of option.paths ?? []) if (!m.paths.includes(path)) m.paths.push(path);
      for (const value of values ?? []) m.all_values.add(value);
    }
  }
  return Object.fromEntries(Object.entries(merged).map(([name, { all_values, ...option }]) =>
    [name, configureOption(option, [...all_values].sort(by_value))]
  ));
};

// Which of an option's values to show, given the one we want (e.g. selected for all cards).
// When it's missing, e.g. the run has fewer frames, we use the closest number, or the default.
// {exact: false} lets us tell users why they don't see what they selected.
/** @type {(option: Option, wanted: string | null | undefined) => { value: string | undefined, exact: boolean }} */
export const resolveOptionValue = (option, wanted) => {
  const values = option.values ?? [];
  if (wanted === undefined || wanted === null)
    return { value: option.defaultValue, exact: true };
  if (values.includes(wanted))
    return { value: wanted, exact: true };
  const target = Number(wanted);
  if (values.length > 0 && wanted !== '' && !isNaN(target) && values.every(v => v !== '' && !isNaN(Number(v)))) {
    /** @type {(v: string) => number} */
    const distance = v => Math.abs(Number(v) - target);
    const closest = values.reduce((best, v) => distance(v) < distance(best) ? v : best);
    return { value: closest, exact: false };
  }
  return { value: option.defaultValue, exact: false };
};

// How users see an option's name, from the visualizations' paths: "debug_maps" -> "Debug maps"
/** @type {(name: string) => string} */
export const optionLabel = name => {
  const text = String(name).replace(/[_-]+/g, ' ').trim();
  return text.charAt(0).toUpperCase() + text.slice(1);
};

// The options in the visualizations' paths (e.g. :frame/output.jpg), and their values in the manifest. The views are
// the project's, and those the app adds to runs created from code (with_run_files: their images by :frame...)
// `views` and `paths` of an option are those that use it: they have files here, and show one picked with it.
/** @type {(views: View[], manifest: Record<string, any> | null | undefined) => { options: Record<string, Option>, parse_errors: Array<{ path: string, message: string }>, should_register: boolean }} */
export const compute_options = (views, manifest) => {
  if (!manifest) return { options: {}, parse_errors: [], should_register: false };
  const manifest_paths = Object.keys(manifest);
  // We expect files for the visualizations but the manifest is empty: maybe the output is still running.
  // We register empty options for now, and again when the manifest is updated.
  if (manifest_paths.length === 0)
    return { options: {}, parse_errors: [], should_register: views.some(view => view.path) };

  const { options, parseErrors } = parseVisualizationOptions(views);
  // the others show every file, or their viewer gets the pattern (generateViewPaths)
  const picks_file = new Set(views.filter(view => (view.display ?? 'single') === 'single').map(view => view.name));
  /** @type {Record<string, Option>} */
  const configured = {};
  for (const [name, option] of Object.entries(options)) {
    try {
      const values = new Set();
      /** @type {Pick<PathOption, "views" | "paths">} */
      const used_by = { views: [], paths: [] };
      option.paths.forEach((path, idx) => {
        if (!picks_file.has(option.views[idx])) return;
        const view_values = calculateOptionValues({ ...option, paths: [path] }, manifest_paths);
        if (view_values.length === 0) return;
        view_values.forEach(value => values.add(value));
        used_by.views.push(option.views[idx]);
        used_by.paths.push(path);
      });
      if (values.size > 0)
        configured[name] = configureOption({ ...option, ...used_by }, [...values].sort(by_value));
    } catch (error) {
      console.warn(`Failed to configure option ${name}:`, error);
    }
  }
  return { options: configured, parse_errors: parseErrors, should_register: true };
}

// Until users pick a value, each run shows its own default (see configureOption):
// its last value when they are numbers (e.g. the last frame), else its first.
/** @type {(option: Option) => "last" | "first"} */
export const defaultRule = option => {
  const values = option.values ?? [];
  return values.length > 1 && option.defaultValue === values[values.length - 1] ? 'last' : 'first';
};
