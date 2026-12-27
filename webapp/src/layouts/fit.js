// How a cover fills its frame. At most this much of an image is cut: photos are 3:2, 4:3, 16:9... others show whole.
const max_cut = 0.16;

// own, ratio: width / height, of the image and of its frame
export const fit_of = (own, ratio) => {
  const known = own || ratio;
  return 1 - Math.min(known / ratio, ratio / known) <= max_cut ? 'cover' : 'contain';
};
