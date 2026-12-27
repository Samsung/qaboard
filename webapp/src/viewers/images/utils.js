// Get the right IIIF endpoint for a file based on its extension.
// imageServers is a mapping like { "default": "/iiif/2/", "raw,hex,dng": "/iiif/cde/" }
export const getIiifEndpoint = (filePath, imageServers) => {
  if (!imageServers || !filePath) return defaultIiifEndpoint(imageServers);
  const ext = filePath.split('.').pop().toLowerCase();
  for (const [extensions, endpoint] of Object.entries(imageServers)) {
    if (extensions === 'default') continue;
    if (extensions.split(',').includes(ext)) return endpoint;
  }
  return defaultIiifEndpoint(imageServers);
}
const defaultIiifEndpoint = imageServers => imageServers?.default || '/iiif/2/';

export const iiif_url = (output_dir_url, path, manifest = null, preferTiff = true, imageServers = undefined) => {
  path = build_image_name(path, manifest, preferTiff)
  // remove the URL's leading "/s"
  let identifier = output_dir_url.replace(/^\/*?s\//, "")
  // IIIF specs require encoding the slashes inside the identifier. `path` is a file's name: its % and # are its own
  identifier = `${identifier}/${encodeURIComponent(path)}`.replace(/\//g, '%2F');
  let endpoint = getIiifEndpoint(path, imageServers);
  let url = `${endpoint}${identifier}`
  return url
}

// Without an image server (or one that can't read the file), what browsers decode is shown as it is
const BROWSER_IMAGES = /\.(png|jpe?g|gif|webp|avif|bmp)$/i;
const file_href = (output_dir_url, name) => `${output_dir_url}/${name.split('/').map(encodeURIComponent).join('/')}`;

// The URLs of a run's image (`path`, as its visualization names it) for the image viewer (image-viewer/sources.js):
// - iiif: the image server's, of the TIFF next to a PNG when there is one (build_image_name)
// - url: what the viewer shows when the image server can't serve it: the file itself, if browsers decode it. When the
//   image server was asked for the TIFF, that is still the PNG the visualization named, not the TIFF
// - href (a link to open it) and file (the server's pixel values): the file the image server reads
// - levelsFromValues: false when a site's own image server shows it (imageServers' other endpoints, e.g. raws it
//   renders into RGB): what it shows isn't the values the server reads, scaled, so the server's levels tiles
//   (backend/backend/api/value_tiles.py) would show another image. The adjustments then apply to what it shows.
export const run_image_urls = (output_dir_url, path, manifest = null, imageServers = undefined) => {
  const name = build_image_name(path, manifest);
  const fallback = BROWSER_IMAGES.test(name) ? name : BROWSER_IMAGES.test(path) ? path : null;
  return {
    iiif: iiif_url(output_dir_url, path, manifest, true, imageServers),
    url: fallback === null ? undefined : file_href(output_dir_url, fallback),
    href: file_href(output_dir_url, name),
    file: file_href(output_dir_url, name),
    levelsFromValues: getIiifEndpoint(name, imageServers) === defaultIiifEndpoint(imageServers),
  };
}

export const build_image_name = (path, manifest = null, preferTiff = true) => {
  // Prefer TIFF over PNG when available
  if (preferTiff && manifest && path.endsWith('.png')) {
    const tiffPath = path.replace(/\.png$/i, '.tiff');
    if (manifest[tiffPath]) {
      path = tiffPath;
    }
  }
  return path
}


export const is_image = visualization => {
  const { type='', path } = visualization;
  if (type.startsWith('image'))
    return true;
  if (path === undefined)
    return false;
  return path.endsWith('png') ||
         path.endsWith('jpg') ||
         path.endsWith('jpeg')||
         path.endsWith('bmp') ||
         path.endsWith('pdf') ||
         path.endsWith('tif') ||
         path.endsWith('tiff')||
         path.endsWith('dng') ||
         path.endsWith('raw') ||
         path.endsWith('hex') ;
}
