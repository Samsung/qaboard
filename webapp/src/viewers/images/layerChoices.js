// What people chose to see over the images of a project: which layers, and which labels and scores (runLayers.js says what the choices are).
// One memory for all the runs of the project's pages: the cards' thumbnails, the image viewers, the exports.
import { usePrefsStore } from '../../stores/prefs';

const no_choices = Object.freeze({});

export const useLayerChoices = project => usePrefsStore(state => state.imageLayers?.[project ?? '']) ?? no_choices;

// change: the choices => the new ones, null for the defaults. From the latest: a click can change several things
export const changeLayerChoices = (project, change) => {
  const { imageLayers, setImageLayers } = usePrefsStore.getState();
  const choices = change(imageLayers?.[project ?? ''] ?? no_choices);
  setImageLayers(project, choices && Object.keys(choices).length ? choices : null);
};
