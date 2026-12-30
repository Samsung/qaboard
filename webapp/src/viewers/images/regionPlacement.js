// Where a region given in the input's pixels is on a run's image: the presets, QA-Board's annotations and those of the
// site's apps all go through place_on_image.
//
// The viewer scales a region from its image's size (imageWidth x imageHeight) to the image shown: enough for a run on the
// whole input. For a run about a region of its input (a collection's crop, ../../utils/runArea.js), the image is often the
// crop: its pixel (0, 0) is the region's corner.
import { area_of, is_box } from '../../utils/runArea';
import { same_aspect } from '../../inputs/annotations';

const size_of = (width, height) => width > 0 && height > 0 ? { width, height } : null;

// Whether the image is the crop, rather than the whole input: some code writes the whole image. By its shape, maybe at another
// scale. `size`: the image's, null when it isn't known: while it loads, and for the files an export will crop. Then we say it's
// the crop, what most code writes: the regions are at a wrong place if it's the whole image, until its size is known.
// `input`: the input's size, null when neither its annotation nor its metadata say it.
const shows_crop = (size, crop, input) => {
  if (!size) return true;
  const like_input = same_aspect(size, input), like_crop = same_aspect(size, { width: crop.w, height: crop.h });
  if (like_input && like_crop) return size.width !== input.width;
  if (like_input || like_crop) return like_crop;
  // neither: the whole image if we can't tell the input's size and the region fits in it
  return !!input || size.width < crop.x + crop.w || size.height < crop.y + crop.h;
};

// The regions, moved by the crop's corner when the image is the crop: their part in the crop, those outside left out
export const place_on_image = (regions, output, size = null) => {
  const area = area_of(output);
  // some time of a video, the whole picture: images are whole
  if (!area || !regions || !is_box(area.region)) return regions;
  const crop = area.region, drawn_on = area.annotation?.region, metadata = output.test_input_metadata;
  const input = size_of(drawn_on?.image_width, drawn_on?.image_height) ?? size_of(metadata?.width, metadata?.height);
  if (!shows_crop(size, crop, input)) return regions;
  return regions.flatMap(region => {
    if (!is_box(region)) return [];
    // drawn on the input at another size
    const sx = input && region.imageWidth ? input.width / region.imageWidth : 1;
    const sy = input && region.imageHeight ? input.height / region.imageHeight : 1;
    const x0 = Math.max(0, region.x * sx - crop.x), x1 = Math.min(crop.w, (region.x + region.w) * sx - crop.x);
    const y0 = Math.max(0, region.y * sy - crop.y), y1 = Math.min(crop.h, (region.y + region.h) * sy - crop.y);
    if (x1 <= x0 || y1 <= y0) return [];
    return [{ ...region, x: x0, y: y0, w: x1 - x0, h: y1 - y0, imageWidth: crop.w, imageHeight: crop.h }];
  });
};
