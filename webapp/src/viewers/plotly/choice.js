// Overlay or side by side: what people pick for a plot, remembered in their browser, for all the runs of the project.
// It wins over qaboard.yaml's `side_by_side`; the snippet to paste there makes it everyone's.
import { usePrefsStore } from '../../stores/prefs';
import { config_visualizations } from '../controls';

// the choice for all the plots of a project, from the View options
export const ALL_PLOTS = '*';

// Whether a visualization of qaboard.yaml is a plot we can compare: figures saved as HTML draw themselves
export const is_plot = view => view?.type === 'plotly/json' || (!view?.type && String(view?.path ?? '').endsWith('plotly.json'));

// The plot's, else the one for all the plots, else undefined: qaboard.yaml or QA-Board decide
export const usePlotChoice = (project, plot) => usePrefsStore(state => {
  const choices = state.plotViews?.[project ?? ''];
  return choices?.[plot] ?? choices?.[ALL_PLOTS];
});

// What to paste in qaboard.yaml: the visualization as it is there, with its choice. `name` and `path`: of the plot
export const plot_yaml = ({ config, name, path, side_by_side }) => {
  const view = config_visualizations(config?.outputs).find(v => name !== undefined ? v.name === name : v.path === path);
  return [
    'outputs:',
    '  visualizations:',
    ...(name !== undefined ? [`    - name: ${JSON.stringify(name)}`, `      path: ${JSON.stringify(view?.path ?? path)}`] : [`    - path: ${JSON.stringify(view?.path ?? path)}`]),
    `      side_by_side: ${side_by_side}`,
  ].join('\n') + '\n';
};
