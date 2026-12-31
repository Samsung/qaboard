// The images the viewer shows. An image is
//   - a string: the URL of an image the browser can decode (PNG, JPEG, WebP...), loaded at once
//   - { url }: the same
//   - { iiif }: the URL of an IIIF Image API service, i.e. without "/info.json": the image is streamed tile by tile,
//     for large images (https://iiif.io/api/image/)
//   - { iiif, url }: the IIIF service, else the image at `url` when the service can't serve it (no image server, a
//     server that doesn't know the file...)
//   - { key, tiles: { width, height, load } }: an image the app draws tile by tile, e.g. numbers through a colormap.
//     load({ scale, x, y }, { signal }) resolves to a canvas of (at most) 256 x 256 cells, each of scale x scale pixels
//     (scale: a power of 2), like the tiles of serverTiles.js. key: what identifies what they show.
// with optional fields:
//   - headers: for { iiif } services that need them, e.g. { Authorization: 'Bearer …' } where cookies don't go (a
//     sandboxed frame, another site): sent with info.json and every tile. Or a function that returns them, called
//     for each request, for tokens that are renewed. The service must allow them from other origins (CORS).
//   - label: shown on the image, e.g. "new" or "reference"
//   - href: a link to the original file, to open it
//   - placeholder: { url, larger, width, height }, a small version of the image, e.g. its thumbnail, shown in its place until
//     its pixels are there (placeholder.jsx). larger: another one, asked for when the image takes more than a moment.
//     width, height: the image's own, when they're known: the viewer then has its proportions from the start. With { loading: true } and no source, it shows while the app looks for the image.
// and any other field the app needs back in its callbacks, e.g. getPixels(image, region).
//
// Images served from another origin need CORS headers (Access-Control-Allow-Origin): the viewer reads the pixels
// it displays for the difference, the values under the pointer and the histograms.

// The images' colors, for their labels: CSS variables on the viewer
export const imageColors = (a, b) => ({
  '--qiv-a': a?.color, '--qiv-a-text': a?.textColor,
  '--qiv-b': b?.color, '--qiv-b-text': b?.textColor,
});

export const normalizeImage = image => {
  if (!image) return null;
  if (typeof image === 'string') return { url: image };
  return image;
};

// What identifies an image: when it changes, the viewer loads another image
export const imageKey = image => {
  const normalized = normalizeImage(image);
  if (!normalized) return null;
  if (normalized.tiles) return `tiles:${normalized.key}`;
  return normalized.iiif ? `iiif:${normalized.iiif}` : `url:${normalized.url}`;
};

// The URL of the IIIF service of `identifier` (e.g. a file path) on an IIIF server, e.g.
//   iiifUrl('https://example.com/iiif/2/', 'runs/1/out.png') => 'https://example.com/iiif/2/runs%2F1%2Fout.png'
// The IIIF specification requires encoding the slashes of identifiers.
export const iiifUrl = (server, identifier) =>
  `${server}${identifier.split('/').map(encodeURIComponent).join('%2F')}`;

// The tile format we ask for. PNG keeps the values exact, JPEG would change them: we use it only if the server
// doesn't serve PNG.
export const iiifTileFormat = info => {
  const profiles = [].concat(info?.profile ?? []);
  const level2 = profiles.some(p => typeof p === 'string' && /level2(\.json)?$/.test(p));
  const formats = [
    ...profiles.flatMap(p => (typeof p === 'object' && p?.formats) || []),
    ...(info?.extraFormats ?? []),
    ...(info?.preferredFormats ?? []),
  ];
  // IIIF v2 servers that don't list formats in their profile (e.g. Cantaloupe) serve PNG
  const lists_formats = profiles.some(p => typeof p === 'object' && Array.isArray(p?.formats));
  if (level2 || formats.includes('png') || !lists_formats) return 'png';
  return 'jpg';
};

const requestHeaders = headers => (typeof headers === 'function' ? headers() : headers) ?? {};

// Tiles asked with `headers`: <img> can't send any, so we fetch them. As bitmaps, not blob: URLs, which pages with a
// strict Content-Security-Policy refuse.
const tilesWithHeaders = headers => ({
  downloadTileStart(context) {
    const abort = new AbortController();
    context.userData.abort = abort;
    fetch(context.src, { signal: abort.signal, headers: requestHeaders(headers) })
      .then(response => response.ok ? response.blob() : Promise.reject(new Error(`the image server answered ${response.status}`)))
      .then(blob => createImageBitmap(blob))
      .then(bitmap => context.finish(bitmap, null, 'imageBitmap'), error => context.fail(`Could not load the tile: ${error.message}`, null));
  },
  downloadTileAbort(context) {
    context.userData.abort?.abort();
  },
});

// The OpenSeadragon tile source of an IIIF image, from its info.json.
// The URL we know wins over the server's id: servers behind proxies often don't know their public URL.
export const iiifTileSource = (info, url, headers) => ({
  ...info,
  '@id': url,
  id: url,
  preferredFormats: [iiifTileFormat(info)],
  ...(headers ? tilesWithHeaders(headers) : {}),
});

// The OpenSeadragon tile source of an image the app draws
const APP_TILE = 256;
export const appTileSource = (key, { width, height, load }) => {
  const maxLevel = Math.max(0, Math.ceil(Math.log2(Math.max(width, height) / APP_TILE)));
  return {
    width,
    height,
    tileSize: APP_TILE,
    tileOverlap: 0,
    minLevel: 0,
    maxLevel,
    // not a URL: OpenSeadragon only names the tile with it
    getTileUrl: (level, x, y) => `${key}|${level}|${x}|${y}`,
    downloadTileStart(context) {
      const abort = new AbortController();
      context.userData.abort = abort;
      const { level, x, y } = context.tile;
      load({ scale: 2 ** (maxLevel - level), x, y }, { signal: abort.signal })
        .then(canvas => context.finish(canvas.getContext('2d'), null, 'context2d'))
        .catch(error => context.fail(error.message, null));
    },
    downloadTileAbort(context) {
      context.userData.abort?.abort();
    },
  };
};

const loadIiifInfo = async (url, signal, headers) => {
  const info_url = `${url}/info.json`;
  let response;
  try {
    response = await fetch(info_url, { signal, headers: { ...requestHeaders(headers), Accept: 'application/json' } });
  } catch (error) {
    if (error?.name === 'AbortError') throw error;
    throw Object.assign(new Error(`Could not reach the image server (${error.message})`), { url: info_url });
  }
  if (!response.ok) {
    const text = await response.text().catch(() => '');
    throw Object.assign(new Error(`The image server answered ${response.status} ${response.statusText}`.trim()), { url: info_url, details: text.slice(0, 500) });
  }
  return response.json();
};

const loadImageSize = (url, signal) => new Promise((resolve, reject) => {
  const img = new Image();
  img.crossOrigin = 'anonymous';
  const abort = () => {
    img.src = '';
    reject(new DOMException('Aborted', 'AbortError'));
  };
  signal?.addEventListener('abort', abort, { once: true });
  img.addEventListener('load', () => {
    signal?.removeEventListener('abort', abort);
    resolve({ width: img.naturalWidth, height: img.naturalHeight });
  });
  img.addEventListener('error', () => {
    signal?.removeEventListener('abort', abort);
    reject(Object.assign(new Error('Could not load the image'), { url }));
  });
  img.src = url;
});

// Resolves to { width, height, tileSource } for OpenSeadragon. Errors have a `url` to help users debug.
export const openImage = async (image, { signal } = {}) => {
  const normalized = normalizeImage(image);
  if (normalized?.tiles) {
    const { width, height } = normalized.tiles;
    return { width, height, tileSource: appTileSource(imageKey(normalized), normalized.tiles) };
  }
  if (normalized?.iiif) {
    let info;
    try {
      info = await loadIiifInfo(normalized.iiif, signal, normalized.headers);
    } catch (error) {
      if (error?.name === 'AbortError' || !normalized.url) throw error;
      // the browser decodes the file itself: what it can't, the IIIF server's error says
      return openImage({ url: normalized.url }, { signal }).catch(() => { throw error; });
    }
    if (!info?.width || !info?.height)
      throw Object.assign(new Error("The image server's info.json has no size"), { url: `${normalized.iiif}/info.json` });
    return { width: info.width, height: info.height, tileSource: iiifTileSource(info, normalized.iiif, normalized.headers) };
  }
  if (normalized?.url) {
    const { width, height } = await loadImageSize(normalized.url, signal);
    return {
      width,
      height,
      tileSource: { type: 'image', url: normalized.url, buildPyramid: true, crossOriginPolicy: 'Anonymous' },
    };
  }
  throw new Error('No image: give a URL, { url }, { iiif } or { tiles }');
};

// A small version of the image, or of a region of it, e.g. for the thumbnails of the regions of interest.
// Only for IIIF images: null otherwise, and for services that need `headers` (thumbnails are <img>: they send none).
export const thumbnailUrl = (image, region = null, height = 48) => {
  const normalized = normalizeImage(image);
  if (!normalized?.iiif || normalized.headers) return null;
  const area = region
    ? [region.x, region.y, region.w, region.h].map(v => Math.max(0, Math.round(v))).join(',')
    : 'full';
  return `${normalized.iiif}/${area}/,${height}/0/default.jpg`;
};
