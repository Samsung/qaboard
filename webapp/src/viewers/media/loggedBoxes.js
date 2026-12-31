// The boxes a run logged (qaboard.Image(boxes=)) on one of its own images, e.g. a detector's on the output it saved: the image viewer shows
// them there too. Only on the file they were logged with: the same path, or the same content, that the manifest's hashes say. An image of the
// same size isn't enough: a flipped one, or another camera's, has it too.
import { is_same_data } from "../../utils/sameData";
import { MEDIA_INDEX, boxRegions, itemAt } from "./media";
import { useMediaModel } from "./useMediaModel";

// The last each key logged. undefined without any
export const boxes_logged_on = (model, path, manifest) => {
  const items = Object.keys(model?.keys ?? {}).filter(key => model.keys[key].kind === 'image').flatMap(key => itemAt(model, key).items)
    .filter(item => item.boxes?.length && (item.path === path || is_same_data(path, manifest?.[path], manifest?.[item.path])));
  return items.length ? items.flatMap(boxRegions) : undefined;
};

// manifest: the run's files. A run that logged nothing isn't asked for it
export const useLoggedBoxes = (output, path, manifest) => {
  const { model } = useMediaModel(manifest?.[MEDIA_INDEX] ? output : undefined, manifest);
  return boxes_logged_on(model, path, manifest);
};
