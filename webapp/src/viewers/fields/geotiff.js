// TIFF files of numbers, with their georeferencing: elevations, satellites' reflectances, float outputs. Read with geotiff.js,
// which loads with the first of them. Which .tif files come here rather than to the image viewer: tiff_kind.js.
// North is up: rasters written from the south are turned. The others, rotated ones too, show as they're written.
import { plane_of } from './values';

export const is_tiff = bytes => ['II*\0', 'MM\0*', 'II+\0', 'MM\0+'].includes(String.fromCharCode(...bytes.subarray(0, 4)));

const USER_DEFINED = 32767;
const POINT = 2;
// Where the centers of the pixels are: [a, b, c, d, e, f], x = a * column + b * row + c, y = d * column + e * row + f
const affine_of = async (directory, keys) => {
  const matrix = directory.hasTag('ModelTransformation') ? await directory.loadValue('ModelTransformation') : null;
  const scale = directory.getValue('ModelPixelScale');
  const tie = directory.getValue('ModelTiepoint');
  let affine;
  if (matrix?.length === 16) affine = [matrix[0], matrix[1], matrix[3], matrix[4], matrix[5], matrix[7]];
  else if (scale && tie?.length === 6) affine = [scale[0], 0, tie[3] - tie[0] * scale[0], 0, -scale[1], tie[4] + tie[1] * scale[1]];
  else return null;
  // the values are areas, from their corner, or points
  if (keys?.GTRasterTypeGeoKey !== POINT) {
    const [a, b, c, d, e, f] = affine;
    affine = [a, b, c + (a + b) / 2, d, e, f + (d + e) / 2];
  }
  return Array.from(affine);
};
const crs_of = keys => {
  const code = [keys?.ProjectedCSTypeGeoKey, keys?.GeographicTypeGeoKey].find(value => value && value !== USER_DEFINED);
  return code ? `EPSG:${code}` : String(keys?.GTCitationGeoKey ?? keys?.PCSCitationGeoKey ?? keys?.GeogCitationGeoKey ?? '').trim() || undefined;
};

const TYPES = { 1: 'uint', 2: 'int', 3: 'float' };

export const open_tiff = async bytes => {
  const { fromArrayBuffer } = await import('geotiff');
  const tiff = await fromArrayBuffer(bytes.buffer.byteLength === bytes.length ? bytes.buffer : bytes.slice().buffer);
  const pages = [];
  const count = await tiff.getImageCount();
  for (let i = 0; i < count; i++) {
    const image = await tiff.getImage(i);
    // not the smaller versions (1) and masks (4) that come with an image
    if (!((image.fileDirectory.getValue('NewSubfileType') ?? 0) & 5)) pages.push(image);
  }
  if (!pages.length) throw new Error('This TIFF file has no image');
  const variables = await Promise.all(pages.map(async (image, page) => {
    const { fileDirectory: directory } = image;
    const [width, height, bands] = [image.getWidth(), image.getHeight(), image.getSamplesPerPixel()];
    const keys = image.getGeoKeys();
    const nodata = image.getGDALNoData();
    const affine = await affine_of(directory, keys);
    const flipped = !!affine && affine[1] === 0 && affine[3] === 0 && affine[4] > 0;
    const about = await Promise.all(Array.from({ length: bands }, (_, band) => image.getGDALMetadata(band).catch(() => null)));
    const number = (band, name) => {
      const value = Number(about[band]?.[name] ?? NaN);
      return Number.isFinite(value) ? value : undefined;
    };
    const kind = TYPES[image.getSampleFormat() ?? 1];
    if (!kind) throw new Error("This TIFF file has complex values: the viewer doesn't read them");
    const type = `${kind}${image.getBitsPerSample()}`;
    const unit = about.map(items => items?.UNITTYPE || undefined)[0];
    const descriptions = about.map(items => items?.DESCRIPTION);
    return {
      name: pages.length > 1 ? `Page ${page + 1}` : '',
      label: bands === 1 && descriptions[0] ? String(descriptions[0]) : undefined,
      unit,
      datatype: type,
      width,
      height,
      steps: bands > 1 ? [{ name: 'band', size: bands, values: Float64Array.from({ length: bands }, (_, band) => band + 1), labels: descriptions.some(Boolean) ? descriptions.map(text => String(text ?? '')) : undefined }] : [],
      read: async ([band = 0]) => {
        const [values] = await image.readRasters({ samples: [band], interleave: false });
        const [scale, add] = [number(band, 'SCALE') ?? 1, number(band, 'OFFSET') ?? 0];
        const missing = nodata === null || nodata !== nodata ? undefined : raw => raw === nodata || (type === 'float32' && raw === Math.fround(nodata));
        const Output = scale === 1 && add === 0 && /^(float(16|32)|u?int(8|16))$/.test(type) ? Float32Array : Float64Array;
        const layout = flipped ? { width, height, start: (height - 1) * width, dy: -width } : { width, height };
        const [a, b, c, d, e, f] = affine ?? [];
        return {
          data: values instanceof Output && !missing && !flipped && scale === 1 && add === 0 ? values : plane_of(values, { Output, missing, scale, add }, layout),
          grid: affine ? {
            from_bottom: flipped,
            affine: flipped ? [a, 0, c, 0, -e, f + (height - 1) * e] : [a, b, c, d, e, f],
            crs: crs_of(keys),
            geographic: keys?.GTModelTypeGeoKey === 2,
            unit: keys?.GTModelTypeGeoKey === 2 ? '°' : undefined,
          } : {},
        };
      },
    };
  }));
  return { format: await affine_of(pages[0].fileDirectory, null) ? 'GeoTIFF' : 'TIFF', variables };
};
