// Client state that belongs to the user, not to the server: favorite projects, the last tuning experiments,
// which groups of milestones are collapsed. Kept in localStorage.
import { create } from "zustand";
import { persist } from "zustand/middleware";
import { is_metrics_view, normalize_view } from "../routing/views";

const empty = {};
const run_name_origins = ['auto', 'always', 'never'];
// how a commit's runs show in Visualizations, see src/layouts/layout.js
export const run_layouts = ['cards', 'sheet', 'tiles', 'rows'];

// The preferences saved in the browser, over the defaults. The contact sheet was a preference of its own
// (`imageContactSheet`) before it became one of the layouts.
export const with_saved = (saved, defaults) => {
  const { imageContactSheet, ...preferences } = saved ?? {};
  return { ...defaults, ...(imageContactSheet ? { runsLayout: 'sheet' } : {}), ...preferences };
};

export const usePrefsStore = create()(persist(
  set => ({
    // project => true
    favorites: {},
    // Milestones older versions saved in this browser: project => { [milestone key]: milestone }.
    // They move to the user's account when they log in (see useImportLegacyMilestones in src/milestones/hooks.js)
    milestones: {},
    // "mine/tuning/denoiser" => true: groups of milestones the user collapsed in the milestones menus
    milestoneGroupsCollapsed: {},
    // "group/repo" => true (expanded) or false (collapsed): the groups users opened or closed in Explore.
    // Others have their default (src/explore/ExplorePage.jsx)
    exploreGroups: {},
    // project => what's in the form of Run tests / tuning, until it is started: {experiment_name, selected_group (the
    // batches, "ci, night-*"), parameter_search (the values to try, as text), values_mode ("table" or "text")...}.
    // What was started is remembered by the server with each batch: "Start from a previous batch" (tuning/history.js)
    tuning: {},
    // which Run tests / tuning form people use: 'new' (the default) or 'previous', kept for a while (tuning/FormVersion.jsx)
    tuningForm: 'new',
    // "system" (follows the OS), "light" or "dark", see src/design/theme.js
    theme: 'system',
    // the colors of a run's simulation: 'blue' or 'pink' (src/simulation/Palette.jsx)
    simulationPalette: 'blue',
    // and their look by day: 'aged' (grey windows, engraved) or 'clean' (white, thin outlines)
    simulationLook: 'aged',
    // project => [metrics]: those people chose to see under its simulations. Others: the project's (src/simulation/RunMetrics.jsx)
    simulationMetrics: {},
    // the window of a simulation's images: its input is 'large', 'small' or 'closed', and whether the area under the images shows (src/simulation/ImagesWindow.jsx)
    simulationInput: 'large',
    simulationAnalysis: true,
    // the windows of a simulation that are closed: {blocks, params, images} => the side, 'left' or 'right' (src/simulation/Panels.jsx)
    simulationClosed: {},
    // the images in the simulation: whether the input shows
    simulationPanelInput: true,
    // a simulation's output shows alone, without the original run's image
    simulationOutputAlone: false,
    // the blocks on one line each, or with all their streams and their whole names
    simulationThinRows: false,
    // how lists of commits look: "comfortable" (a few lines per commit) or "compact" (one line per commit)
    commitListDensity: 'comfortable',
    // a branch's commit list shows its Trends (numbers and chart above the commits): closed until users open it
    branchTrendsOpen: false,
    // what runs' names start with: their batch and database. "auto" when the runs shown come from several, "always" or "never"
    runNameOrigin: 'auto',
    // the app's sidebar shows only icons
    siderCollapsed: false,
    // the values the image viewers write on the pixels, when zoomed in: 'image' (their own), 'display' or 'off'
    imagePixelValues: 'image',
    // the view of the image viewers' analysis panel: 'histogram', 'profiles' or 'stats'
    imageAnalysis: 'histogram',
    // ...and what it measures: the displayed values ('display') or the images' own ('image')
    imageAnalysisValues: 'display',
    // the image viewers show the values under the pointer (and, with several references, how far apart the images are)
    imageDetails: true,
    // with several references stacked, the image viewers show them all together (else one at a time), unless the page's link says
    referencesTogether: true,
    // with 3 results or more, run cards compare them on one line ('line'), or show their metrics and settings matrices ('matrices')
    comparisonDetails: 'line',
    // the run cards' metrics matrix: a row per result ('results'), per metric ('metrics'), or the longer list down the rows ('auto')
    metricsMatrixLayout: 'auto',
    // the run cards' Plotly figures of a file zoom and pan with the same file's figures in the other cards (else only
    // with their reference's, in the same card)
    plotsZoomTogether: true,
    // project => { [visualization, or '*' for all of them]: 'overlay' | 'side-by-side' }: how people want to see their Plotly
    // plots compared. Others: what qaboard.yaml says, else what suits the plot (viewers/plotly/)
    plotViews: {},
    // project => [names]: the order people gave the visualizations of the runs' cards. Others: the default (viewers/viewOrder.js)
    visualizationsOrder: {},
    // { prose, code: boolean }: whether the text viewers wrap long lines, per kind of file. Those people didn't choose: prose
    // wraps, code doesn't (viewers/text.jsx)
    textWrap: {},
    // the audio viewers draw waveforms in dB (viewers/audio/)
    audioWaveformDb: false,
    // over the runs' sounds and videos, what people marked on their input and the run didn't use (viewers/timedAnnotations.js)
    timedAnnotations: false,
    // project => true: run cards are as wide as the page, whatever width qaboard.yaml sets them (outputs.style.width)
    cardsFullWidth: {},
    // the width of the run pane (components/runPane/), in px. null: about half of the page
    runPaneWidth: null,
    // project => { [section key]: folded }: the sections of runs users folded or unfolded (src/attention/). Others have
    // their default: those with nothing to see start folded
    sectionsFolded: {},
    // how a commit's runs show in Visualizations (src/layouts/): 'cards', 'sheet' (a contact sheet: the image viewers show
    // their images in one row, without their toolbar until users ask for it), 'tiles' or 'rows'
    runsLayout: 'cards',
    // project => what users said of the sensor of its raw images: CFA, black level... (see the image viewer's `sensor`)
    imageSensor: {},
    // project => the size of the differences users look for in "Where they differ": { min, max } in pixels, or null
    imageDiffSize: {},
    // annotation source => { [group id]: shown }: the groups of annotations users picked to see in the Inputs viewer, where they
    // annotate. Those they didn't pick: QA-Board's show, an app's if they're theirs.
    annotationGroups: {},
    // project => the id of the set of annotations people drew into last there ('': in any project)
    annotationDrawInto: {},
    // set of annotations => its labels on the keys 1-9, in their order (inputs/labelKeys.js). Nothing until people label in it.
    // The 40 sets used last
    annotationLabels: {},
    // the colors of the regions people mark: 'set' (whose they are) or 'label'
    annotationColorBy: 'set',
    // project => { [layer]: { on, name } }: the layers people turned on or off over its runs' images: a set of annotations, a
    // whole namespace, the boxes runs log... (viewers/images/runLayers.js). Nothing for those they didn't touch
    imageLayers: {},
    // runs show only the settings of their configuration that not all runs share
    hide_shared_settings: true,
    // runs' long settings (paths, commands, lists) are shortened with "…": click one to see them all in full
    shorten_long_settings: true,
    // project => the last scope users picked on its page: "mine" or "all"
    listScope: {},
    // project => whether users last hid the CI's batches on its page (the default hides them, see useListScope)
    listHideCi: {},
    // what the project pages list, as users last picked: "batches" or "commits". null: the default (see CiCommitList)
    listView: null,
    // project => 'runs' or 'commits': what its page opens on, as users last picked with the switch on top of it. Others: the
    // default (src/runs/home.js)
    projectHome: {},
    // project => { scope, days, ci, metrics }: how users last looked at its runs (remembered_query in src/runs/state.js)
    runsView: {},
    // the Runs page's plots are folded
    runsPlotsFolded: false,
    // the lines runs' local changes changed, above the runs and in the run's panel, are folded
    codeFolded: false,
    // other emails in users' git config: their commits are theirs too (the server reads it, see backend/mine.py)
    git_emails: [],
    // batch id => {failed, at}: the batches users dismissed from the home page's "Needs attention", with how many
    // runs had failed. They come back if more fail.
    homeDismissed: {},
    // the metrics view the sidebar's "Metrics" opens: 'summary', 'metrics-table' (each run's values) or 'metrics-diff' (their
    // changes). Saved before views were renamed: 'table-kpi', 'table-compare' (normalize_view reads them)
    metricsView: 'summary',
    // project => true: users hid the guide of the projects whose runs have neither visualizations nor metrics
    setupGuideDismissed: {},
    // project => true: users folded the "Things to try" on top of the project's page (web.showcases)
    showcasesFolded: {},
    // project => the settings of the last export: how files are named, the files, links or copies... (src/export/plan.js)
    exportLast: {},
    // export settings users saved: [{id, name, project (null: all projects), settings}]
    exportPresets: [],
    // the Feedback button at the bottom right of the pages (feedback/Feedback.jsx). Hidden, feedback is in the cheat sheet and Ctrl+K
    feedbackButton: true,
    // project => { [key]: true }: the logged media keys users pinned on top of run cards (viewers/media/)
    mediaPins: {},
    // project => { [group]: true }: the groups of logged media keys users collapsed
    mediaGroupsCollapsed: {},
    // project => { [metadata key]: 'log' | 'linear' }: the scale users picked for a key's range on the Inputs page.
    // Others have the one guessed from their values (inputs/scale.js)
    metadataScales: {},

    // the tab of the commit page's picker (commitPage/HeaderPickers.jsx) people last used, for the new results and for
    // references: 'commits', 'batches' or 'milestones'
    pickerTab: { new: 'commits', reference: 'commits' },
    // ...and whose batches it lists: 'mine' or 'project'
    pickerBatches: 'mine',

    toggleFavorite: project => set(state => ({
      favorites: { ...state.favorites, [project]: !state.favorites[project] },
    })),
    forgetLegacyMilestones: projects => set(state => ({
      milestones: Object.fromEntries(Object.entries(state.milestones).filter(([project]) => !projects.includes(project))),
    })),
    toggleMilestoneGroup: path => set(state => {
      const { [path]: collapsed, ...others } = state.milestoneGroupsCollapsed;
      return { milestoneGroupsCollapsed: collapsed ? others : { ...others, [path]: true } };
    }),
    // `default_expanded`: what the group shows without a choice, not remembered: the list only keeps users' choices
    setExploreGroup: (path, expanded, default_expanded) => set(state => {
      const { [path]: _previous, ...others } = state.exploreGroups;
      return { exploreGroups: !!expanded === default_expanded ? others : { ...others, [path]: !!expanded } };
    }),
    setPickerTab: (side, tab) => set(state => ({ pickerTab: { ...state.pickerTab, [side]: tab } })),
    setPickerBatches: whose => set({ pickerBatches: whose }),
    setTheme: theme => set({ theme }),
    setSimulationPalette: palette => set({ simulationPalette: palette }),
    setSimulationInput: size => set({ simulationInput: size }),
    setSimulationClosed: closed => set({ simulationClosed: closed }),
    setSimulationPanelInput: shows => set({ simulationPanelInput: shows }),
    setSimulationOutputAlone: alone => set({ simulationOutputAlone: alone }),
    setSimulationThinRows: thin => set({ simulationThinRows: thin }),
    setSimulationAnalysis: shows => set({ simulationAnalysis: shows }),
    setSimulationLook: look => set({ simulationLook: look }),
    // null: the project's again
    setSimulationMetrics: (project, metrics) => set(state => {
      const { [project]: _previous, ...others } = state.simulationMetrics;
      return { simulationMetrics: metrics ? { ...others, [project]: metrics } : others };
    }),
    setFeedbackButton: shown => set({ feedbackButton: !!shown }),
    setSiderCollapsed: collapsed => set({ siderCollapsed: !!collapsed }),
    setImagePixelValues: values => set({ imagePixelValues: values }),
    setImageAnalysis: view => set({ imageAnalysis: view }),
    setImageAnalysisValues: values => set({ imageAnalysisValues: values }),
    setImageDetails: shown => set({ imageDetails: !!shown }),
    setRunPaneWidth: width => set({ runPaneWidth: width }),
    setRunsLayout: layout => set({ runsLayout: run_layouts.includes(layout) ? layout : 'cards' }),
    // `by_default`: what the section does without a choice, not remembered: the list only keeps users' choices
    setSectionFolded: (project, key, folded, by_default) => set(state => {
      const { [key]: _previous, ...others } = state.sectionsFolded?.[project ?? ''] ?? {};
      return { sectionsFolded: { ...state.sectionsFolded, [project ?? '']: !!folded === by_default ? others : { ...others, [key]: !!folded } } };
    }),
    setPlotsZoomTogether: on => set({ plotsZoomTogether: !!on }),
    // view: undefined to go back to the default. For all the plots ('*'), it replaces the choices made plot by plot
    setPlotView: (project, plot, view) => set(state => {
      const { [plot]: _previous, ...others } = plot === '*' ? {} : state.plotViews?.[project ?? ''] ?? {};
      return { plotViews: { ...state.plotViews, [project ?? '']: view ? { ...others, [plot]: view } : others } };
    }),
    // order: undefined to go back to the default
    setVisualizationsOrder: (project, order) => set(state => {
      const { [project ?? '']: _previous, ...others } = state.visualizationsOrder ?? {};
      return { visualizationsOrder: order ? { ...others, [project ?? '']: order } : others };
    }),
    setAudioWaveformDb: on => set({ audioWaveformDb: !!on }),
    setTimedAnnotations: on => set({ timedAnnotations: !!on }),
    setTextWrap: (kind, on) => set(state => ({ textWrap: { ...state.textWrap, [kind]: !!on } })),
    setCardsFullWidth: (project, on) => set(state => {
      const { [project ?? '']: _previous, ...others } = state.cardsFullWidth ?? {};
      return { cardsFullWidth: on ? { ...others, [project ?? '']: true } : others };
    }),
    setReferencesTogether: on => set({ referencesTogether: !!on }),
    setComparisonDetails: details => set({ comparisonDetails: details === 'matrices' ? 'matrices' : 'line' }),
    setMetricsMatrixLayout: layout => set({ metricsMatrixLayout: ['results', 'metrics'].includes(layout) ? layout : 'auto' }),
    setImageSensor: (project, sensor) => set(state => ({ imageSensor: { ...state.imageSensor, [project]: sensor } })),
    // choices: { [group id]: shown }, merged
    setAnnotationGroups: (source, choices) => set(state => ({ annotationGroups: { ...state.annotationGroups, [source]: { ...state.annotationGroups[source], ...choices } } })),
    setAnnotationColorBy: annotationColorBy => set({ annotationColorBy }),
    setAnnotationLabels: (id, labels) => set(state => ({ annotationLabels: Object.fromEntries([...Object.entries(state.annotationLabels).filter(([other]) => other !== id).slice(-39), [id, labels]]) })),
    setAnnotationDrawInto: (project, id) => set(state => ({ annotationDrawInto: { ...state.annotationDrawInto, [project ?? '']: String(id), '': String(id) } })),
    // choices: null to go back to the default
    setImageLayers: (project, choices) => set(state => {
      const { [project ?? '']: _previous, ...others } = state.imageLayers ?? {};
      return { imageLayers: choices ? { ...others, [project ?? '']: choices } : others };
    }),
    setImageDiffSize: (project, size) => set(state => ({ imageDiffSize: { ...state.imageDiffSize, [project]: size } })),
    setCommitListDensity: density => set({ commitListDensity: density === 'compact' ? 'compact' : 'comfortable' }),
    setBranchTrendsOpen: open => set({ branchTrendsOpen: !!open }),
    setRunNameOrigin: origin => set({ runNameOrigin: run_name_origins.includes(origin) ? origin : 'auto' }),
    setGitEmails: emails => set({ git_emails: [...new Set(emails.map(e => e.trim().toLowerCase()).filter(e => e.includes('@')))] }),
    // `latest`: when the batch last got a run: it comes back if it runs again
    dismissHomeBatch: (id, failed, latest = null, now = Date.now()) => set(state => ({
      // "Needs attention" shows a week: older dismissals can go
      homeDismissed: {
        ...Object.fromEntries(Object.entries(state.homeDismissed ?? {}).filter(([, d]) => now - new Date(d.at).getTime() < 30 * 24 * 3600 * 1000)),
        [id]: { failed, latest, at: new Date(now).toISOString() },
      },
    })),
    setMetricsView: view => set({ metricsView: is_metrics_view(normalize_view(view)) ? normalize_view(view) : 'summary' }),
    setShowcasesFolded: (project, folded) => set(state => ({ showcasesFolded: { ...state.showcasesFolded, [project]: !!folded } })),
    dismissSetupGuide: project => set(state => ({ setupGuideDismissed: { ...state.setupGuideDismissed, [project]: true } })),
    setListScope: (project, scope) => set(state => ({ listScope: { ...state.listScope, [project]: scope } })),
    setListHideCi: (project, hide) => set(state => ({ listHideCi: { ...state.listHideCi, [project]: !!hide } })),
    setProjectHome: (project, page) => set(state => ({ projectHome: { ...state.projectHome, [project]: page === 'runs' ? 'runs' : 'commits' } })),
    rememberRunsView: (project, query) => set(state => ({ runsView: { ...state.runsView, [project]: { ...state.runsView?.[project], ...query } } })),
    setCodeFolded: folded => set({ codeFolded: !!folded }),
    setRunsPlotsFolded: folded => set({ runsPlotsFolded: !!folded }),
    setListView: view => set({ listView: ['batches', 'commits'].includes(view) ? view : null }),
    setExportLast: (project, settings) => set(state => ({ exportLast: { ...state.exportLast, [project]: settings } })),
    // a preset with the same name, for the same projects, is replaced
    saveExportPreset: ({ name, project = null, settings }) => set(state => {
      const others = (state.exportPresets ?? []).filter(p => !(p.name === name && (p.project ?? null) === project));
      const id = `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 6)}`;
      return { exportPresets: [...others, { id, name, project, settings }] };
    }),
    deleteExportPreset: id => set(state => ({ exportPresets: (state.exportPresets ?? []).filter(p => p.id !== id) })),
    toggleMediaPin: (project, key) => set(state => {
      const { [key]: pinned, ...others } = state.mediaPins?.[project ?? ''] ?? {};
      return { mediaPins: { ...state.mediaPins, [project ?? '']: pinned ? others : { ...others, [key]: true } } };
    }),
    toggleMediaGroup: (project, group) => set(state => {
      const { [group]: collapsed, ...others } = state.mediaGroupsCollapsed?.[project ?? ''] ?? {};
      return { mediaGroupsCollapsed: { ...state.mediaGroupsCollapsed, [project ?? '']: collapsed ? others : { ...others, [group]: true } } };
    }),
    // `guessed`: the key's scale without a choice, not remembered: the list only keeps users' choices
    setMetadataScale: (project, key, scale, guessed) => set(state => {
      const { [key]: _previous, ...others } = state.metadataScales?.[project ?? ''] ?? {};
      return { metadataScales: { ...state.metadataScales, [project ?? '']: scale === guessed ? others : { ...others, [key]: scale === 'log' ? 'log' : 'linear' } } };
    }),
    toggleHideSharedSettings: () => set(state => ({ hide_shared_settings: !state.hide_shared_settings })),
    toggleShortenLongSettings: () => set(state => ({ shorten_long_settings: !state.shorten_long_settings })),
    setTuningForm: version => set({ tuningForm: version === 'previous' ? 'previous' : 'new' }),
    updateTuning: (project, form) => set(state => ({
      tuning: { ...state.tuning, [project]: { ...state.tuning[project], ...form } },
    })),
  }),
  // New preferences don't need a new version: the saved state is merged into the defaults above, so preferences saved
  // before they existed get their default. A new version without a `migrate` function would drop everything users saved.
  { name: 'qaboard-prefs', version: 1, merge: with_saved },
));

export const useCardsFullWidth = project => usePrefsStore(state => !!state.cardsFullWidth?.[project ?? '']);
// undefined: the default order
export const useVisualizationsOrder = project => usePrefsStore(state => state.visualizationsOrder?.[project ?? '']);
export const useTuningForm = project => usePrefsStore(state => state.tuning[project] ?? empty);
// whatever was saved, "comfortable" or "compact"
export const useCommitListDensity = () => usePrefsStore(state => state.commitListDensity === 'compact' ? 'compact' : 'comfortable');
// "auto", "always" or "never"
export const useRunNameOrigin = () => usePrefsStore(state => run_name_origins.includes(state.runNameOrigin) ? state.runNameOrigin : 'auto');


// Until October 2026 those preferences were saved by redux-persist, in IndexedDB via localForage.
// We move them over once, then delete the old data: it also cached all the projects.
export async function migrateFromReduxPersist() {
  const flag = 'qaboard-prefs-migrated';
  try {
    if (localStorage.getItem(flag)) return;
    // Without the old database (new users, other browsers), there is nothing to migrate
    const databases = await indexedDB.databases?.();
    if (databases && !databases.some(db => db.name === 'localforage')) {
      localStorage.setItem(flag, '1');
      return;
    }
    // localForage's IndexedDB database and store: its values are what it was given, here strings
    const { createStore, get, del } = await import("idb-keyval");
    const store = createStore('localforage', 'keyvaluepairs');
    const raw = await get('persist:root', store);
    if (raw) {
      const root = typeof raw === 'string' ? JSON.parse(raw) : raw;
      const parse = slice => typeof slice === 'string' ? JSON.parse(slice) : slice;
      const projects = parse(root.projects)?.data ?? {};
      const tuning = parse(root.tuning) ?? {};
      const favorites = {};
      const milestones = {};
      for (const [project, data] of Object.entries(projects)) {
        if (data?.is_favorite) favorites[project] = true;
        if (data?.milestones && Object.keys(data.milestones).length > 0) milestones[project] = data.milestones;
      }
      usePrefsStore.setState(state => ({
        favorites: { ...favorites, ...state.favorites },
        milestones: { ...milestones, ...state.milestones },
        tuning: { ...tuning, ...state.tuning },
      }));
    }
    localStorage.setItem(flag, '1');
    if (raw) await del('persist:root', store);
  } catch (error) {
    console.warn('Could not migrate preferences from the previous version', error);
  }
}
