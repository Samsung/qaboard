# Image viewer

A React component to compare images: **side by side**, with a **wipe**, **one at a time** in place, or as their
**difference**, with synced deep zoom, the **values of the pixels** (the image's own: raw, 16-bit, float...) written on
them when zoomed in, full screen, regions of interest, histograms, row and column profiles, statistics and display adjustments. It is [QA-Board](https://github.com/Samsung/qaboard)'s image viewer, and
works in any React app.

It depends on React (19.2+) and [OpenSeadragon](https://openseadragon.github.io/) (6.x) only.

```jsx
import { ImageViewer } from '@qaboard/image-viewer';
import '@qaboard/image-viewer/style.css';

<ImageViewer image="/results/new/out.png" reference="/results/ref/out.png" />
```

- [Install](#install)
- [Usage](#usage): images, comparison modes, more than two images, comparing with other images, pixel values (the image's or the displayed ones), regions of interest, [layers](#layers), editable regions, sync
- [Props](#props)
- [The difference](#the-difference)
- [Theming](#theming)
- [How it works](#how-it-works)
- [Development and publishing](#development-and-publishing)


## Install
The package is built from QA-Board's repository:

```bash
cd webapp
npm ci
npm run build:image-viewer      # => build-image-viewer/
cd build-image-viewer
npm pack                        # => qaboard-image-viewer-0.1.0.tgz
```

then, in your app:

```bash
npm install react react-dom openseadragon@^6.1.1 /path/to/qaboard-image-viewer-0.1.0.tgz
```

Once it's on a registry (see [Publishing](#publishing)): `npm install @qaboard/image-viewer openseadragon`.

Import the stylesheet once, e.g. next to your app's entry point: `import '@qaboard/image-viewer/style.css'`.


## Usage

### Images
An image is a URL, or an object:

```jsx
// A plain image (PNG, JPEG, WebP...), loaded at once
<ImageViewer image="/results/out.png" />

// With labels, shown on the images and in the pixel values, maybe in their own colors (else blue and purple)
<ImageViewer
  image={{ url: '/results/new/out.png', label: 'ISP v2' }}
  reference={{ url: '/results/ref/out.png', label: 'ISP v1', color: '#cf0494', textColor: '#fff' }}
/>

// Large images, streamed tile by tile from an IIIF image server (e.g. Cantaloupe or IIPImage):
// the URL of the image's IIIF service, without "/info.json"
<ImageViewer image={{ iiif: 'https://iiif.example.com/iiif/2/runs%2F42%2Fout.tiff', href: '/files/runs/42/out.tiff' }} />
```

`iiifUrl(server, path)` builds the URL of a file on servers whose identifiers are paths:
`iiifUrl('https://iiif.example.com/iiif/2/', 'runs/42/out.tiff')`.

Where cookies don't reach the image server (the viewer in a sandboxed frame, or on another site), give the IIIF
service's `headers`: they're sent with info.json and every tile. A function is called for each request, e.g. for a
token that you renew. With `url` too, the plain image shows when the service refuses (an expired token, a page whose
Content-Security-Policy doesn't allow the server). The regions' thumbnails don't show: `<img>` sends no headers.

```jsx
<ImageViewer image={{ iiif, headers: { Authorization: `Bearer ${token}` }, url: preview }} />
```

While a large image loads, a small version of it can show in its place: its `placeholder`, with the image's own size
when you know it, so that the page doesn't move. `larger`, another URL, is only asked for when the image takes more than
a moment. Without `iiif` nor `url`, and with `loading: true`, it shows alone, e.g.
while your app asks for the image's URL.

```jsx
<ImageViewer image={{ iiif, url, placeholder: { url: thumbnail, width: 6000, height: 4000 } }} />
```

The images don't have to be "new" and "reference": compare an output with the input, two stages of a pipeline, two
algorithms... The labels say which is which.

> **CORS**: the viewer reads the pixels it displays (for the difference, the values and the histograms). Images served
> from another origin need an `Access-Control-Allow-Origin` header.

An image can also be drawn by your app, tile by tile, e.g. numbers through a colormap: `{ key, tiles: { width, height, load } }`.
See [images drawn from numbers](#images-drawn-from-numbers).

### Comparison modes
Users pick the mode in the toolbar, or with the keys 1 to 4. To control it, e.g. to apply it to all the viewers of a
page or to save it in the URL:

```jsx
const [mode, setMode] = useState('side-by-side');
<ImageViewer image={a} reference={b} mode={mode} onModeChange={setMode} />
```

The same goes for `diff` / `onDiffChange` (how the difference is computed), `adjustments` / `onAdjustmentsChange`,
`pixelValues` / `onPixelValuesChange` and `analysis` / `onAnalysisChange` (the view of the analysis panel: histogram,
row and column profiles, or statistics; QA-Board saves it in the user's preferences). Without them, the viewer keeps its own state, from
`defaultMode`, `defaultDiff`...

### More than two images
Give the other images in `more`: each image then shows in a tile, in the order given, all zoomed and panned together.

```jsx
<ImageViewer
  image={{ url: '/results/new/out.png', label: 'new' }}
  reference={{ url: '/results/ref/out.png', label: 'ref' }}
  more={[
    { url: '/results/v1.2/out.png', label: 'v1.2' },
    { url: '/results/tuning-7/out.png', label: 'tuning #7', color: '#0ea2ac', textColor: '#111418' },
    // keeps its tile while your app looks for the image, so that the tiles don't move when it comes
    { label: 'nightly', loading: true },
  ]}
/>
```

One image is the **baseline**, by default the first: the others are compared with it, like an image with its reference.
It has an icon on its name. Users click another image's name to make it the baseline (`anchor`, `onAnchorChange`:
its place in the list); an image with `canAnchor: false` can't be. QA-Board controls it: the baseline is the new image, or the
reference users click (its tab is then selected too). The modes become:

- **Grid**: every image in its tile, with how far it is from the baseline
- **Wipe**: each image against the baseline, in the order they show (the earlier one on the left), the dividers move together
- **Single**: one image at a time, in place: <kbd>t</kbd> or a click shows the next, <kbd>Shift</kbd>+<kbd>1</kbd>…<kbd>9</kbd>
  the image of that number (`shown`, `onShownChange`)
- **Difference**: the baseline, and each image's difference with it, in the order they show (the earlier one − the later one)

The tiles are the same in every mode but single: switching modes moves nothing. Above the images, a panel shows the
pixel under the pointer in every image with its difference from the baseline's, and **how far apart** the images are:
the mean difference of the colors of their views, for every pair, so that it follows the zoom. Clicking a pair shows
those two images alone, with everything the viewer does for two images (blind test, the regions, the difference's
legend...); **All N images** goes back. An image picked in the **vs** menu gets its own tile, after the others: it
replaces none of them, and the baseline stays. `details` / `onDetailsChange` hides the panel, e.g. to remember that users
closed it (with two images, it hides the values under the pointer).

What compares two images (the analysis panel, the values' difference in the readout of a pair) compares the baseline
with the first of the other images. `compact` shows the images in one row and hides the toolbar until users click
**⋯**: QA-Board uses it for its contact sheet, where each run is a row. With `onCompactChange`, the images also have a
**Regular view** button, which calls it with `false`. Images without a `color` get the viewer's:
blue, purple, magenta, teal, violet, then gray. Swapping and blind tests are for two images.

Each tile has its own OpenSeadragon viewer, two in the wipe and difference modes (its image and the baseline): with 5
images that is up to 10 viewers. They don't share a WebGL context limit (they draw on 2D canvases), but they do fetch
and draw tiles: keep it to a handful of images.

### Comparing with other images
Users often want to compare an image with something else than its reference: its ground truth, the input, another
stage of the pipeline... List those images in `compareWith`: the toolbar then shows **vs reference ▾**, a menu with a
search box, the reference first, then your images by `group`, with thumbnails for IIIF images. The image picked shows
instead of the reference, in every mode, with its name and a file icon on its label, in its own color (teal, or its
`color`). The undo button next to the menu, or <kbd>c</kbd>, goes back to the reference; <kbd>c</kbd> again goes back
to the image picked last.

```jsx
<ImageViewer
  image={{ iiif: '/iiif/2/runs%2F42%2Fout%2F0001.png', label: 'new' }}
  // optional: `detail` says what it is, in the menu
  reference={{ iiif: '/iiif/2/runs%2F41%2Fout%2F0001.png', label: 'reference', detail: 'The same file in the reference run' }}
  compareWith={[
    { id: 'gt/0001.png', image: { iiif: '/iiif/2/runs%2F42%2Fgt%2F0001.png' }, group: 'Suggested', detail: 'Same name, in gt/' },
    { id: 'input.png', image: { iiif: '/iiif/2/runs%2F42%2Finput.png' }, group: 'This run' },
  ]}
/>
```

Say whose image each item is with `source` (`{ id, label, color?, textColor? }`), e.g. the new run or the reference: its
name on the image and in the toolbar starts with it ("new · gt/0001.png"). With items of several sources, the menu lists
those of one at a time (**Files of**), and switching source with an image picked picks the item with the same `label`
there. Searching finds everyone's. Give `image`, `reference` and `more` a `name`, e.g. "0001.png": it shows after their
label while another file is shown with them.

An item's `label` is its `id` by default; folders are muted in the menu. Without a reference, the menu reads
**Compare with…**: the image shows alone until users pick one. Control what's compared (`compared`, `onComparedChange`:
an id, or `null` for the reference) to pick the same in several viewers: QA-Board compares the image of every run of
a page with that run's file of the same name. When a viewer has no item with the id, it compares with the reference,
and says the image is missing.

Say where a pick applies with `compareScopes` (`[{ value, label, title?, phrase? }]`, the first by default), e.g. every
run of the page or this one only: the menu shows them under **Apply to**, the message after a pick ends with the
`phrase` ("Comparing with gt/0001.png in every run"), and you get the scope back to store the pick where it belongs.
`comparedNote` shows next to the name in the toolbar, e.g. "this run" when a run differs from the others.

The viewer doesn't know where the images come from: QA-Board lists the files of the run, the likeliest first (the same
name in another folder, names that start alike next to it).

#### The target of both images
With a reference, the menu asks what the image picked is: **Instead of it** (the default, above), **Next to it** (the
three images show, as with [more than two images](#more-than-two-images)), or **As the target of both**, e.g. the input
both images come from, or a ground truth. The images stay new and reference, and the toolbar
reads **vs reference · target input.png**. Picking a target switches to **Difference**, where each image shows as its
difference with the target (labelled "− input.png"), and the middle shows which is further from it: red where new is
further, blue where it is closer, the faded target where they're as far. With more than two images, every tile, the
baseline too, shows its difference with the target. Control it with `comparedAs` (`'image'`, `'beside'` or `'target'`) and
`onComparedAsChange`.

### Pixel values: the image's, or the displayed ones
There are two kinds of values, and the viewer always says which one users look at:

- **Image values**: the file's own, e.g. 10-bit RGB, 16-bit gray, float depth, raw. What algorithms compute on.
- **Displayed values**: the 8-bit sRGB colors on the screen. Image servers and browsers convert images to show them
  (16-bit to 8-bit, raw to RGB...), and zoomed out a screen pixel averages many image pixels. They're what users see,
  not the data.

Without more, the viewer only knows the displayed values. Give it `getPixels` to read the image's: they show under the
pointer next to the displayed ones (labelled `image` and `display`; for 8-bit images, whose `mode` is `L`, `LA`, `RGB`,
`RGBA` or `RGBX`, only the image's, unlabelled), and on the pixels when users zoom in, with a quiet badge: the image's
format for images with more than 8 bits (e.g. `I;16`), nothing for 8-bit ones, "displayed values, 8-bit" when they're
the displayed ones, and a small spinner while they load. Users switch between them in the toolbar's values menu, or hide
them with <kbd>p</kbd>.

```jsx
const getPixels = async (image, { x, y, w, h }, { signal }) => {
  const params = new URLSearchParams({ path: image.path, x, y, w, h });
  const response = await fetch(`/api/pixels?${params}`, { signal });
  if (!response.ok) throw new Error(`Can't read the values: ${response.status}`);
  const [height, width, channels = 1] = response.headers.get('X-Shape').split(',').map(Number);
  return { data: new Uint16Array(await response.arrayBuffer()), width, height, channels, mode: 'I;16' };
};

<ImageViewer image={{ iiif, path: 'runs/42/out.tiff' }} getPixels={getPixels} />
```

It resolves to the region's values as a flat array, row by row, channel by channel (`{ data, width, height, channels?,
mode? }`, a typed array is best), or as rows of pixels, each a number or an array of channels (`{ values, mode? }`, like
numpy's `image[y:y+h, x:x+w].tolist()`). `mode` says what they are. Your fields (here `path`) are passed back.

The viewer asks for **tiles of 64×64 pixels** (aligned on multiples of 64, cut at the image's edges): the tile under the
pointer, and the tiles in view once the values are written on the pixels. It keeps the last 512, sends only the latest
request while users move the pointer, and asks again for a tile that failed after 10 s. Most of the time goes to
decoding the image on the server: cache the decoded images there. A server could be:

```python
@app.route("/api/pixels")
def pixels():
  x, y, w, h = (int(request.args[k]) for k in "xywh")
  image = read_image(request.args["path"])  # a numpy array (height, width[, channels]), cached
  region = np.ascontiguousarray(image[y:y+h, x:x+w], dtype="<u2")
  return Response(region.tobytes(), mimetype="application/octet-stream",
                  headers={"X-Shape": ",".join(map(str, region.shape))})
```

JSON works too, but binary is about 3× smaller and needs no parsing. QA-Board's server is
`GET /api/v1/output/image/pixels?image_url=…&x=…&y=…&w=…&h=…&format=binary` (backend/backend/api/image.py): it
answers with the values' type and shape in `X-Pixels-Dtype` and `X-Pixels-Shape`, and keeps the decoded images on disk.

### Tiles from the images' own values
The viewer draws 8-bit tiles: with more bits (16-bit, float, raw), adjustments like a gain stretch 8-bit steps, and
the difference misses changes smaller than a step. Apps that can read the values give tiles computed from them, drawn
over the viewer's own rendering (`serverTiles.js`, `serverLayers.jsx`):
- `getLevelsTile(image, { scale, x, y, tone })`: the adjustments' tone (`Tone` in `index.d.ts`: a channel, exposure,
  gamma, brightness, contrast, in that order, clipped after each like an SVG filter) applied to the image's values, as
  something to draw (an `ImageBitmap`). Asked for images with more than 8 bits (from `getPixels`' answers) when the
  tone changes the display; the rest of the adjustments (sharpen, invert, false colors) apply over it. Not for images
  with `levelsFromValues: false`, whose display isn't their values (e.g. raws an image server renders into RGB): the
  adjustments apply to what shows.
- `getDiffTile(image, other, { scale, x, y, aggregation }, { signal })`: per cell and RGB channel, |image − other| of
  its pixels, in the 0-255 display scale, coded in 8 bits (0: none, then 14 codes per doubling from 255/65535/2;
  `DIFFERENCES` decodes them). For images of the same size. **Any change** shows every difference, **Absolute**
  amplifies them; the other measures stay on the displayed colors, and where they show no difference but the values
  differ, their faintest color (`renderDiff`'s mask in `diffRenderer.js`): never more than a larger difference.

  `aggregation` says what a cell keeps of its pixels' differences, when it covers more than one (`scale` > 1):
  `'max'`, the largest (the default: one pixel that differs shows from afar), `'rms'`, their root mean square (how
  strong the differences are around there, e.g. noise or what a codec loses), or `'mean'`. Only **Absolute** asks for
  another than `'max'`: the others need only where the values differ. With `getDiffTile`, **Absolute** has a select
  for it, **Zoomed out: largest / RMS / mean** (`diff.aggregation`, `AGGREGATIONS`); at 1:1 or closer they're the same.

While the difference's tiles load, a small spinner shows in its legend; nothing once they show (the legend's tooltip
says what they show), and a warning only where some failed: there, the difference is of the displayed colors.

A tile has 256×256 cells, each `scale`×`scale` pixels of the image (`scale` a power of 2, cut at the image's edges);
tile (x, y) starts at pixel (256·scale·x, 256·scale·y). The viewer asks for the tiles in view at the zoom, aborts those
that leave it, waits for sliders to stay still 250 ms, and shows a new setting's tiles only once all those in view
arrived: until then, its own rendering. Zoomed in or out, tiles of other scales stand in for those on their way.
QA-Board's server computes them (`backend/backend/api/value_tiles.py`); the playground fakes them in JavaScript.

### Images drawn from numbers
The colors of a simulation's field or of elevations only stand for its values: a difference of colors means nothing. Give images your
app draws (`{ key, tiles }`: `load({ scale, x, y }, { signal })` resolves to a canvas of 256×256 cells, like the tiles above), `getPixels` for
the values, and `numeric`, that says what the viewer can't know:
- `getDifferenceTile(first, second, { scale, x, y }, { signal })`: the difference, drawn by your app from the numbers. `differenceKey`:
  what it depends on besides the images, e.g. its scale.
- `refused`: a sentence that says why there's no difference (e.g. other grids), instead of it.
- `renderHeader({ controller, tiles, images, sizes, names, order, comparing, mode })`: shows above the images, instead of the values under the
  pointer, e.g. a color bar.

What's about colors goes: the adjustments, the measures of the difference, the analysis panel. The modes, the zoom, the sync, the
regions and the keys are the same as for other images. It's for an image and its reference: not yet for `more` images. QA-Board's viewer of
fields (`src/viewers/fields/`) uses it.

### Raw images: analysis by channel of the sensor
With `getPixels`, the analysis panel (<kbd>a</kbd>) measures the image's own values too: **Image values**, next to
its views. Its histograms, row and column profiles and statistics are then per channel of the sensor's color filter
array (CFA): R, Gr, Gb and B, R G B, or each sub-pixel of the cells (R1 to R4 in Tetra...), on the values at full
resolution. Views up to 2 million pixels are read whole, larger ones in strips across them, by requests of 256×256.
Values above the white level are never cut: the histogram's axis goes to the highest value.

That's up to 32 requests and 4 MB for each view, and a sample on large ones. Apps that can aggregate the values where
they are give `getImageAnalysis` (and `getImageHighlight`, for the pixels in a range): the viewer then reads only the
patch it guesses the sensor from, and sends the region and which channel each pixel is in. The types are in
`index.d.ts` (`ImageAnalysisRequest`, `ImageAnalysis`). QA-Board's server does it over every pixel of the view
(`GET /api/v1/output/image/analysis` and `/highlight`, backend/backend/image_analysis.py): about a second for 100
million 16-bit pixels, 300 kB.

The histogram's **log x** and **log y** buttons, in its corner, put the values or the counts on a log scale: the dark
values of HDR or linear images spread out, rare values (hot pixels, a few clipped ones) show. The log scale of the
values is log10(1 + v): integers keep one bin each for the small values. It isn't offered when values go below 0.
**fit each** scales each curve to its own highest bin (their shapes compare, their heights don't), and the last
button makes the histogram taller. Hovering reads each bin's share of a channel's values, and how many.

A card says what the sensor is, with a diagram of the CFA, and where each value comes from:

1. what users set (the **Sensor** button: pattern, cell size, offset, black level), in the `sensor` prop
   (`{ kind, pattern, block, offset, blackLevel, grouping }`): control it to remember it, e.g. per project,
2. the image's metadata: return it from `getPixels` as `sensor`,
3. the pixels: the CFA guessed from a 256×256 patch at the center of the view, the bit depth from the largest value.

```jsx
const getPixels = async (image, region, { signal }) => {
  // ...
  return {
    data, width, height, channels: 1, mode: 'I;16',
    // all optional: what you know
    sensor: {
      cfa: { pattern: 'GRBG', block: 2 },  // Tetra; 1 for Bayer, 3 for Nona... the pattern of the file's first pixel
      bitDepth: 10, blackLevel: 64,        // whiteLevel: 2^bitDepth - 1 by default
      source: "the file's header",         // shown to users
      fields: { pattern: 'GRBG', samplePerPixel: '2x2', pedestal: 64 },  // the metadata used, shown to users
    },
  };
};
```

How the CFA is guessed (`cfa.js`): the mean over a period of the CFA (2 × the cell size, in both directions) has all
the colors in equal parts. Each pixel minus that mean leaves its color's difference, and noise and the scene's
details. For each cell size from 1×1 to 9×9, we measure how much the position in the period explains it (R², with an F
test for significance), and keep the smallest size that explains about as much as the best (multiples explain it too).
The cells start where they're most uniform, the greens are the diagonal whose cells are most alike period by period,
and red is assumed on the top row: one channel can't tell red from blue, the card says so. The guess is checked on the
4 quarters of the patch for its confidence. Images whose pixels each have one of R, G or B set are read exactly.
Sub-pixels with consistently different levels (e.g. long and short exposures) are reported.

### Regions of interest
Users step through regions (with thumbnails for IIIF images), or copy the region in view:

```jsx
<ImageViewer
  image={image}
  regionSets={[
    // in the pixels of the image, or of an image of another size: they're scaled
    { id: 'charts', label: 'Charts', regions: [{ x: 120, y: 80, w: 400, h: 300, label: 'ColorChecker', imageWidth: 4000, imageHeight: 3000 }] },
    // found on demand, when users pick the set
    { id: 'auto', label: 'Where they differ', regions: found, loading, error, load: () => findRegions() },
  ]}
  defaultRegionSet="charts"
/>
```

The regions of the set shown are outlined on the images, with their labels while there's room: a click on a label
shows its region, <kbd>o</kbd> or the eye button hides the outlines. Sets of regions to look at together, e.g.
annotations, take `overview: true`: picking them shows the whole image with all their regions outlined, until users
pick one. Their regions can say more about themselves (`description`, `detail`, `tags`, `fields`, `href`), shown under the thumbnails.
With `announce: true` the regions button says when the set has regions ("4 annotations", with `noun`), and `section`
groups sets in the menu:

```jsx
{ id: 'defects', label: 'Defects', section: 'Annotations', overview: true, announce: true, noun: 'annotations', regions: [
  { x: 10, y: 20, w: 30, h: 40, label: 'Noise', color: '#e5484d', tags: ['night'], fields: { Importance: 'High' }, href: 'https://…', hrefLabel: 'Open in Defects' },
] }
```

Control the set shown (`regionSet`, `onRegionSetChange`) to show the same in several viewers, and add your own actions
to the regions menu with `regionActions`: QA-Board's finds where the images differ for all the runs of a page, then
ranks the runs.

### Layers
Sets of regions that show **together**, each on or off: the ground truth, a detector's boxes, its reference's.

```jsx
<ImageViewer
  image={image}
  layers={[
    { id: 'gt', label: 'truth/cars', owner: 'by Bob', group: 'truth/', section: 'Annotations', color: '#72ca9b', line: 'dotted', regions: [
      { x: 10, y: 20, w: 30, h: 40, label: 'car', description: "Half hidden by the tree:\nthe detector shouldn't miss it" },
    ] },
    { id: 'new', label: 'Boxes of new', color: '#2d72d2', regions: detections },
    { id: 'reference', label: 'Boxes of reference', color: '#9752fe', line: 'dashed', regions: reference_detections },
  ]}
  defaultShownLayers={['gt', 'new']}
/>
```

- The toolbar's **Layers** menu lists them, by `section`, with how many regions each has. Layers with the same `group` are under it, with
  a checkbox for all of them. Region sets, if you give some too, are under **Find regions**: picked one at a time, over the layers.
- **Colors**: a region's `color` always wins. Else its layer's, or its `labelColor` (a color per label) for an image that has regions in one layer
  only. Layers keep their color whatever shows. Their swatch has the color of their regions, when they all have the same.
  `line` (`solid`, `dashed`, `dotted`) tells layers apart without the colors.
- **Labels** are written on the image for up to 60 regions, never one over another, and once for the same box with the same `labels` in several
  layers. The others show under the pointer.
- **What a region is**: pointing at it shows its layer and its `description` (plain text with line breaks). Selecting it, in the list or
  by its label, zooms in and shows them above the image.
- **Filters**: when regions have `labels` (a list) or a `score`, the menu can hide a label, or the scores under a minimum, in all the layers.
  Control them with `layerFilters` (`{ hiddenLabels, minScore }`) and `onLayerFiltersChange`.
- **Hidden isn't "nothing found"**: what the filters hide, and the layers with `expected: true` that are off, are said above the image ("Hidden:
  Boxes of reference (12) · person (3)"), with a button to show them.
- <kbd>[</kbd> and <kbd>]</kbd> step through the regions of the layers shown, in the layers' order. `focus: true` opens the viewer on the first
  region of a layer when it shows alone.
- Control them with `shownLayers` and `onShownLayersChange(ids, { shown, layers, group })`: `layers` are those that changed, `group` the group users
  checked, if they did, e.g. to turn on the layers it gets later. `layerGroupsKept` lists the groups to show even with one layer.
  With `onLayersReset`, the menu has **Back to the default** (`layersResetText`, to call it something else).
- The button says how many show, "Layers 1/3". When users would know them better by another name, give it: `layersText="3 sets of annotations"`.

### Editable regions
Users can also draw rectangles and change them, e.g. to annotate an image. It's opt-in: give the regions to edit, and
update them from the callbacks (the viewer doesn't keep them).

```jsx
const [regions, setRegions] = useState([{ id: 1, x: 120, y: 80, w: 400, h: 300, label: 'chart' }]);
const [selected, setSelected] = useState(null);

<ImageViewer
  image={image}
  editableRegions={regions}
  selectedRegion={selected}
  onRegionSelect={setSelected}
  // with it, a Draw button (r): users drag a rectangle on the image
  onRegionCreate={({ x, y, w, h, imageWidth, imageHeight }) => setRegions(rs => [...rs, { id: Date.now(), x, y, w, h, imageWidth, imageHeight }])}
  onRegionChange={(id, { x, y, w, h }) => setRegions(rs => rs.map(r => r.id === id ? { ...r, x, y, w, h } : r))}
  onRegionDelete={id => setRegions(rs => rs.filter(r => r.id !== id))}
/>
```

- **Draw**: the Draw button or <kbd>r</kbd>, then drag on the image, or click twice. <kbd>Shift</kbd> makes a square, <kbd>Alt</kbd> draws from the
  center, <kbd>Space</kbd> moves the rectangle while you draw it, <kbd>Esc</kbd> drops it. A drag draws also over other regions; the handles of the
  selected one still adjust it. The wheel zooms and the picture pans at its edges, also in the middle of a drag; <kbd>Space</kbd>+drag, the middle
  button or two fingers pan. Drawing stops after a rectangle (`keepDrawing` goes on), or with <kbd>Esc</kbd>. Without it,
  <kbd>Ctrl</kbd>+drag (<kbd>Cmd</kbd>) draws one. Control it with `drawing` / `onDrawingChange`; `drawingLabel` says next to the pointer what the
  next one will be.
- **Select**: click a region; where several are stacked, the smallest, then the next one at each click. A click elsewhere unselects it, so does
  <kbd>Esc</kbd>. <kbd>[</kbd> <kbd>]</kbd> go to the previous and the next one, <kbd>z</kbd> zooms to it and back. Control it with `selectedRegion` /
  `onRegionSelect`; `focusRegion` shows one, `hoveredRegion` / `onRegionHover` link the image with your list.
- **Change**: drag the selected region to move it (<kbd>Shift</kbd>: along one direction), a handle or anywhere on a side to resize it (<kbd>Shift</kbd> keeps
  its proportions, <kbd>Alt</kbd> its center); the arrows move it by a pixel (<kbd>Shift</kbd>: 10), <kbd>Delete</kbd> deletes it. `onRegionChange`
  is called once users release it, stop pressing the arrows for a moment, or do something else (with `reason`: `'move'`, `'resize'` or `'nudge'`).
  <kbd>Ctrl</kbd>+<kbd>Z</kbd> calls `onUndo`, <kbd>Ctrl</kbd>+<kbd>Shift</kbd>+<kbd>Z</kbd> `onRedo`: the app has the regions, it knows what to put back.
- **Label**: `renderSelectedRegion(region)` shows next to the selected region, and follows it. <kbd>Enter</kbd> and double-clicks call `onRegionEdit`, the
  digits `onRegionLabelKey`. Its content stays mounted from a region to another, and when a new region gets its real id: give it a `key` if it must start afresh.
- **Many**: <kbd>Shift</kbd>+click calls `onRegionToggle` (give `ticked` back), <kbd>Ctrl</kbd>+<kbd>D</kbd> or <kbd>Alt</kbd>+drag `onRegionDuplicate`,
  <kbd>Ctrl</kbd>+<kbd>C</kbd> and <kbd>V</kbd> `onRegionCopy` and `onRegionPaste`.
- Every key works only when you give its callback: without `onRegionLabelKey`, <kbd>1</kbd>–<kbd>4</kbd> pick the mode.
- Regions are in **whole pixels, inside the image**: of the image shown, or of an image of `imageWidth` x `imageHeight`
  (e.g. the full-size image an annotation was drawn on, shown here downscaled): they're scaled like `regionSets`', and
  edits stay in their own pixels. Drawn rectangles come in the pixels of the image shown, with its size.
- `readOnly: true` regions show without handles, and can be selected. Elsewhere on the image, drags still pan and the
  wheel zooms.
- They're edited on the first image (not in tiles of more than two images). For users without a pointer, offer a way
  to add a rectangle (`centeredRect(size)` makes one in the middle of the image) and to type its coordinates: the
  arrows then move it.

### Blind test
**Blind test** (next to Swap, or <kbd>h</kbd>) shows the images in a random order, called A and B in the labels, the
values under the pointer, the histograms and the menus. **Reveal** then shows which was which, and **Done** goes back
to the image first. To run one test over several viewers, control it: QA-Board shuffles each viewer of the page with
its own coin, from the test's seed.

```jsx
const [swapped, setSwapped] = useState(false);
const [test, setTest] = useState(null); // { seed, swapped: when it started, revealed }
// heads or tails for this viewer and this test, e.g. a hash of the seed and an id of the viewer
const shuffled = !!test && coin(test.seed, id);
<ImageViewer
  image={a}
  reference={b}
  swapped={swapped !== shuffled}
  onSwappedChange={() => setSwapped(s => !s)}
  // what showed first when the test started is A
  blindTest={test && { a: test.swapped !== shuffled ? 'B' : 'A', revealed: test.revealed }}
  onBlindTestChange={action => {
    if (action === 'start') setTest({ seed: Math.random(), swapped, revealed: false });
    else if (action === 'reveal') setTest(t => ({ ...t, revealed: true }));
    else { setTest(null); setSwapped(false); }
  }}
/>
```

Toggling (<kbd>t</kbd>) flips `swapped`, and never changes the mode: control `swapped` and `mode` so that all the viewers
stay in step.

### Synced viewers
Viewers with the same `syncKey` zoom and pan together, when their images have the same aspect ratio (whatever their
resolution), and show a cross where the pointer is on the others. Viewers off-screen catch up when they show.

```jsx
<ImageViewer image={rgb} syncKey="scene-12" />
<ImageViewer image={depth} syncKey="scene-12" />
```


## Props
| Prop | Type | Default | |
|---|---|---|---|
| `image` | URL or `{ url \| iiif, label?, color?, textColor?, href?, ... }` | required | The image. `color`: of its label (blue by default, purple for `reference`), `textColor`: of the label's text (white). With both `iiif` and `url`, `url` is shown when the IIIF service can't serve the image |
| `reference` | same, or `null` | `null` | What it's compared with. `detail`: what it is, in the **vs** menu |
| `more` | images, or `{ label, loading }` / `{ label, missing }` | `[]` | [More images](#more-than-two-images) to compare, each in its tile |
| `anchor`, `defaultAnchor`, `onAnchorChange` | index | `0` | With `more`: the baseline, the image the others are compared with |
| `shown`, `defaultShown`, `onShownChange` | index | `0` | With `more`: the image shown in single mode |
| `details`, `defaultDetails`, `onDetailsChange` | boolean | `true` | The values under the pointer; with `more`, of every image, and how far apart they are |
| `compact`, `onCompactChange` | boolean | `false` | With `more`: one row of images, the toolbar on demand, and with the callback a button to leave it |
| `quietToolbar` | boolean | `false` | The secondary tools and the hints show only on hover or focus (not in full screen): e.g. for pages with many viewers |
| `valuesBelow` | boolean | `false` | The values under the pointer show on a line under the images, with the images' size, instead of above them |
| `outside` | `{ tools, values, analysis, icons?, gap?, evenly?, tileColors?, onStageSize?, sensor?, showRegions?, onShowRegionsChange?, fullScreen? }` or `null` | `null` | Elements of the app where the viewer puts its tools (in groups, with captions), the values under the pointer and the analysis panel, instead of around its images: e.g. one toolbar for the viewer selected. An element that is `null`: they don't show, e.g. for the other viewers. `icons`: React nodes, by the names of `icons.js`. `gap`: the space between the images (4), for apps that frame each; `evenly`: it grows with the room left at the sides of the images, by as much; `tileColors`: the colors of more than two images, in their order (`[{ color, textColor }]`); `onStageSize(width, height)`: the size of the images together, for what the app draws around them. With more than two images, how they compare is a page of the analysis. The regions of interest have two pages there too, in the place of the analysis: where the images differ (the sets with `difference`), and the other sets. `showRegions` (`false`, `'presets'` or `'differences'`) and `onShowRegionsChange` control them. `sensor`: `{ place, element?, open?, onOpenChange? }`, for apps where the sensor's settings are always those of the same viewer, e.g. of the raw input: the viewer that has the tools gives `place(element)` where they go, and the one that gets it as `element` puts its own there. `fullScreen`: `{ on, onChange(on) }`: `f` asks the app to put its own page in full screen, with these elements. The tools have no button for it: the app has its own (`onChange` can return a promise: people see why it fails). Without it, only the viewer goes full screen, with its tools around the images again. Then `maxHeight` includes the lines above the images |
| `compareWith` | `[{ id, image, label?, source?, group?, detail?, title?, unavailable?, loading? }]` | `[]` | [Other images](#comparing-with-other-images) users can compare with instead of the reference |
| `compared`, `defaultCompared`, `onComparedChange` | `string \| null` | `null` | The id of the image of `compareWith` compared with, `null`: the reference |
| `maxImages`, `added`, `onAddedChange` | number, `string[]` | `null`, `[]` | Each image of `compareWith` gets a **+**, that adds it next to those compared, up to this many images in all. `added`: the ids of those added |
| `comparedAs`, `defaultComparedAs`, `onComparedAsChange` | `'image' \| 'beside' \| 'target'` | `'image'` | With a reference, what the image picked is: in its place, next to it, or [the target of both](#the-target-of-both-images) |
| `compareScopes`, `compareScope`, `onCompareScopeChange` | `[{ value, label, title?, phrase? }]`, `string` | `[]` | Where a pick applies, e.g. `'all'` the runs or this `'run'` |
| `withoutReference`, `onWithoutReferenceChange` | boolean | `false` | With `onWithoutReferenceChange`, the menu also offers the image alone, without its reference. `withoutReference`: it's what users picked |
| `comparedNote` | `string` | | Next to what's compared with, in the toolbar |
| `mode`, `defaultMode`, `onModeChange` | `'side-by-side' \| 'wipe' \| 'single' \| 'difference'` | `'side-by-side'` | How they're compared |
| `diff`, `defaultDiff`, `onDiffChange` | `{ method, gain?, max?, scale?, aggregation?, layout? }` | `{ method: 'perceptual' }` | [The difference](#the-difference), its scale (`scale: 'log'`, else linear), what it shows zoomed out with `getDiffTile` (`aggregation`), and whether the images show on its sides (`layout: 'between'`, the default) or not (`'alone'`) |
| `adjustments`, `defaultAdjustments`, `onAdjustmentsChange` | `{ brightness, contrast, gamma, sharpen, channel, falseColor, invert }` | none | How images look. Only the display changes. |
| `pixelValues`, `defaultPixelValues`, `onPixelValuesChange` | `'image' \| 'display' \| 'off'` | `'image'` | [Values](#pixel-values-the-images-or-the-displayed-ones) written on the pixels when zoomed in. `'image'` needs `getPixels`, else they're the displayed ones. |
| `getPixels` | `(image, { x, y, w, h }, { signal }) => Promise<{ data, width, height, channels?, mode? } \| { values, mode? }>` | | The image's own values, by tiles of 64×64 |
| `getLevelsTile`, `getDiffTile` | `(image, { scale, x, y, tone }, { signal }) => Promise<CanvasImageSource>`, `(image, other, { scale, x, y, aggregation }, { signal }) => Promise<{ width, height, codes }>` | | [Tiles computed from the images' own values](#tiles-from-the-images-own-values): the adjustments' tone, the difference |
| `getImageAnalysis`, `getImageHighlight` | `(image, request, { signal }) => Promise<ImageAnalysis \| null>`, `Promise<ImageHighlight>` | | The [analysis of the image values](#raw-images-analysis-by-channel-of-the-sensor) of the view, and the pixels in a range, computed by the app, e.g. on its server: the viewer doesn't read the view with `getPixels`. `null` when the app can't for that image: the viewer reads it with `getPixels` |
| `numeric` | `{ getDifferenceTile, differenceKey, refused?, renderHeader? }` | | For [images drawn from numbers](#images-drawn-from-numbers) |
| `imageValuesUnavailable` | `string` | | Without `getPixels`, why the image's own values aren't available, e.g. "Log in to read the images' own values" |
| `onViewChange` | `({ x, y, w, h, width, height }) => void` | | Told the region of the image in view, in its pixels (and the image's size), once users stop zooming and panning. Give a stable function |
| `onUse` | `(feature) => void` | | Told when users pin a pixel (`'pixel_pin'`), flip through more than two images (`'flip'`) or open the analysis panel (`'histogram'`, `'analysis'`), e.g. to count usage |
| `analysis`, `defaultAnalysis`, `onAnalysisChange` | `'histogram' \| 'profiles' \| 'stats'` | the one picked last on the page | The view of the analysis panel under the images (<kbd>a</kbd> shows it) |
| `showAnalysis`, `defaultShowAnalysis`, `onShowAnalysisChange` | `boolean` | `false` | Whether the analysis panel is open |
| `analysisValues`, `defaultAnalysisValues`, `onAnalysisValuesChange` | `'display' \| 'image'` | `'display'` | What the analysis measures: the displayed values, or the [image's own](#raw-images-analysis-by-channel-of-the-sensor) (needs `getPixels`) |
| `sensor`, `defaultSensor`, `onSensorChange` | `{ kind?, pattern?, block?, offset?, blackLevel?, grouping? }` | automatic | What users set about the sensor of raw images |
| `sensorRemembered` | `string` | | Where it's remembered, shown to users, e.g. "for the project" |
| `syncKey` | `string` | | Viewers with the same key are synced |
| `regionSets` | `[{ id, label, regions?, loading?, error?, load?, empty?, settings?, section?, overview?, difference?, announce?, noun? }]` | `[]` | Regions of interest |
| `regionSet`, `defaultRegionSet`, `onRegionSetChange` | `string \| null` | | The set shown (`null`: the full image) |
| `layers` | `[{ id, label, regions?, color?, line?, owner?, group?, section?, expected?, focus?, loading?, error? }]` | `[]` | [Regions that show together](#layers) |
| `shownLayers`, `defaultShownLayers`, `onShownLayersChange` | `string[]`, `(ids, { shown, layers, group }) => void` | `[]` | The layers on |
| `layerFilters`, `defaultLayerFilters`, `onLayerFiltersChange` | `{ hiddenLabels, minScore }` | none | The labels and scores hidden in all the layers |
| `layerGroupsKept`, `onLayersReset`, `layersResetText` | `string[]`, `() => void`, `string` | | Groups shown even with one layer. The menu's **Back to the default** |
| `layersText` | `string` | "Layers 1/3" | What the layers' button says |
| `regionActions` | `[{ id, label, icon?, title?, onClick }]` | `[]` | Your actions in the regions menu |
| `editableRegions` | `[{ id, x, y, w, h, label?, color?, imageWidth?, imageHeight?, readOnly?, ticked? }]` | | [Regions users edit](#editable-regions) on the first image |
| `selectedRegion`, `defaultSelectedRegion`, `onRegionSelect` | id or `null` | `null` | The editable region selected |
| `drawing`, `defaultDrawing`, `onDrawingChange`, `keepDrawing` | `boolean` | `false` | Whether users draw a rectangle by dragging (r) |
| `onRegionCreate`, `onRegionChange`, `onRegionDelete` | `({ x, y, w, h, imageWidth, imageHeight })`, `(id, { x, y, w, h }, { reason })`, `(id)` | | Drawn, moved or resized, deleted |
| `drawingLabel` | `{ text, color? }` | | What the next rectangle will be, shown at the pointer |
| `hoveredRegion`, `onRegionHover` | id or `null` | | The region pointed at, by your app, or on the image |
| `focusRegion` | `{ id }` | | Zooms to a region. A new object does it again |
| `renderSelectedRegion` | `(region) => ReactNode` | | Shown next to the selected region. Give a stable function |
| `onRegionEdit`, `onRegionToggle`, `onRegionLabelKey` | `(id)`, `(id)`, `(digit) => boolean` | | Enter or double-click, Shift+click, the keys 1 to 9 (`true`: used) |
| `onRegionDuplicate`, `onRegionCopy`, `onRegionPaste` | `(id, { x, y, w, h })`, `(id)`, `() => boolean` | | Ctrl+D or Alt+drag, Ctrl+C, Ctrl+V |
| `onUndo`, `onRedo`, `canUndo`, `canRedo` | `() => void`, `boolean` | | Ctrl+Z, Ctrl+Shift+Z or Ctrl+Y (Cmd), and their buttons: the app undoes the last change |
| `onImageSize` | `({ width, height }) => void` | | The first image's size, once known |
| `onImageError` | `({ message, url?, details? }) => void` | | Why the first image doesn't show, when it fails: e.g. to show another version of it |
| `swapped`, `defaultSwapped`, `onSwappedChange` | `boolean` | `false` | The reference shows first. Control it to swap several viewers at once |
| `blindTest`, `onBlindTestChange` | `{ a: 'A' \| 'B', revealed? } \| null` | | [A blind test](#blind-test), controlled, e.g. for every viewer of a page |
| `maxHeight` | `number \| (windowHeight) => number` | `h => h - 160` | The highest images can be |
| `theme` | `'light' \| 'dark'` | the system's | Or use the [CSS variables](#theming) |
| `notice`, `toolbarExtra` | React nodes | | Your own things in the toolbar |
| `className`, `style` | | | On the viewer's root |

The types are in `index.d.ts`. The package also exports helpers: `iiifUrl`, `thumbnailUrl`, `openImage`,
`DIFF_METHODS`, `AGGREGATIONS`, `normalizeDiff`, `diffAt`, `regionAsYaml`, `scaleRegion`, `clipRegion`, `centeredRect`, `clampRect`,
`snapRect`, `MODES`.

### Keyboard
Anywhere on the page: for the viewer in full screen, else whose tools are `outside`, else under the mouse, else that has the focus, else the one used
last if it's in view, else the first in view. <kbd>1</kbd>–<kbd>4</kbd> the mode, <kbd>t</kbd> toggle: in single mode
the other image (like a click on the image), else swap the sides (or the order of the difference alone), <kbd>+</kbd> <kbd>−</kbd> <kbd>0</kbd> zoom, <kbd>p</kbd> pixel values, <kbd>a</kbd> analysis panel,
<kbd>h</kbd> blind test (then reveal, then end), <kbd>c</kbd> compare with the reference, or the image of `compareWith` picked last, <kbd>f</kbd> full screen (<kbd>Esc</kbd> leaves), <kbd>[</kbd> <kbd>]</kbd> previous / next region, <kbd>o</kbd> the regions' outlines. With editable regions:
<kbd>r</kbd> draw, <kbd>[</kbd> <kbd>]</kbd> select the previous / next one, the arrows move it, <kbd>Enter</kbd> edits its label, <kbd>z</kbd> zooms to it, <kbd>Delete</kbd> deletes it, <kbd>Esc</kbd> drops what's being dragged, then unselects, then stops drawing. [All of them](#editable-regions). The wheel or a pinch zooms, a drag pans, a
double-click zooms in.


## The difference
| `method` | Setting | What it shows |
|---|---|---|
| `absolute` | `gain` (×1 to ×64) | Each channel of \|new − reference\|, amplified. Black where identical. |
| `signed` | `gain` | Luma of new − reference: red where new is brighter, blue where darker. |
| `perceptual` | `max` (1% to 30%) | Perceived color difference in the YIQ space (Kotsarenko and Ramos, as in pixelmatch), as a fraction of the largest possible. |
| `deltaE` | `max` (ΔE 1 to 20) | CIEDE2000 color difference. Under 1 it is imperceptible, about 2.3 just noticeable. |
| `exact` | | In red, the pixels that differ at all. |

By default the difference shows between the two images (new | difference | reference), all synced: zoom or pan any of
them. Click **Difference** again (or press <kbd>4</kbd> again) to see it alone, larger.

Heatmaps show small differences in yellow and large ones (up to `max`) in black, over a faded copy of the image that
tells where you are. A legend says what the colors mean. Hovering shows the difference per channel, and the method's
measure, e.g. ΔE.

The colors start a bit into the colormap (`FAINTEST`, 10%): its first color, pale yellow (white for **Signed**), looks
like the faded image around it, and the smallest differences shown would hide in it. The diverging colormap of
**Signed** is resampled for even perceptual steps, as light at the same distance from its center on both sides.

**Log** (`scale: 'log'`, for the methods with a setting) gives small differences more of the colors: 1% of the
setting shows like 15% does on the linear scale, e.g. to see noise next to large differences. The legend says
"log", and `diffAt`'s `amount` follows the scale.

It is computed on what the viewer **displays**: 8-bit sRGB at the screen's resolution. Zoomed out, a screen pixel is a
downscaled version of many image pixels, and small differences can average out: zoom to 1:1 or more to compare every
pixel. For the full images, compare them on a server (QA-Board's "Where they differ" regions do).


## Theming
The viewer follows the system's light or dark theme, or `theme`. To match your app, override its CSS variables:

```css
.qiv {
  --qiv-text: #1c2127;            --qiv-text-muted: #5f6b7c;
  --qiv-surface: #fff;            --qiv-surface-alt: #f6f7f9;
  --qiv-border: rgba(17, 20, 24, 0.15);
  --qiv-hover: rgba(143, 153, 168, 0.18);
  --qiv-pressed: rgba(45, 114, 210, 0.16);
  --qiv-accent: #2d72d2;          /* active buttons, links */
  --qiv-primary: #2d72d2;         /* the image's label */
  --qiv-warning: #c87619;         /* the reference's label, changed adjustments */
  --qiv-danger: #cd4246;
  --qiv-stage: #1c2127;           /* behind the images */
  --qiv-pane: #111418;
  --qiv-shadow: 0 2px 10px rgba(17, 20, 24, 0.2);
  --qiv-mono: ui-monospace, monospace;
}
```

The defaults have no specificity (`:where`): any rule wins. QA-Board's are in `webapp/src/viewers/images/image-viewer-theme.css`.
The viewer inherits the font of the page.


## How it works
| File | |
|---|---|
| `ImageViewer.jsx` | The component: layout per mode, toolbar, keyboard, regions |
| `comparison.js` | The OpenSeadragon viewers of the two images, loading, sync, reading the displayed pixels. React subscribes to it. |
| `sync.js` | Groups of viewers that zoom and pan together (`syncKey`) |
| `sources.js` | Images (URLs, IIIF) to OpenSeadragon tile sources. PNG tiles when the server has them: JPEG would change the values. |
| `metrics.js` | The difference methods (YIQ, CIEDE2000...), used without WebGL, for the values under the pointer, and by the tests |
| `diffRenderer.js` | The difference on the GPU: one WebGL context shared by all the viewers (browsers keep ~16 per page) |
| `overlays.jsx` | Drawn over the images: the difference, the highlighted values, pixel values, crosshairs, minimap |
| `exportMenu.jsx`, `viewPicture.js` | Copy and save: each image, each difference, or all that shows as one picture, drawn from the page's canvases and names |
| `panels.jsx` | Values under the pointer, histograms, adjustments, regions |
| `histogram.js`, `highlightRenderer.js` | Histograms, and the range of values highlighted from them, on the GPU (one more WebGL context shared by all the viewers) |
| `analysis.js`, `analysisPanel.jsx`, `profilePlot.jsx` | The analysis panel: histogram, row and column profiles, statistics of the view (displayed values) |
| `cfa.js`, `imageAnalysis.js`, `regionValues.js`, `histogramScale.js`, `sensorPanel.jsx` | The analysis of the image's own values: CFAs and their guess, reading the view with `getPixels` (or asking `getImageAnalysis`), the histograms' bins and log scales, the sensor's card |
| `adjustments.js` | Display adjustments, as an SVG filter: they don't touch the pixels we read |
| `regionEditor.jsx`, `regionEditing.js`, `regionLayout.js` | Editable regions: the overlay that draws, moves and resizes them, its geometry, and where handles, labels and the app's panel go (pure functions) |
| `surface.js` | What the editor needs of a picture to edit regions over it: another viewer (e.g. a player) gives its own |
| `layers.js` | Layers: which color and line each region has, the menu's groups |
| `regions.js`, `pixels.js`, `colormaps.js` | Helpers |
| `ui.jsx`, `icons.js`, `image-viewer.css` | Buttons, menus, icons (from Blueprint): the viewer doesn't need a UI kit |

Notes on OpenSeadragon 6: the viewer uses its canvas drawer, not the default WebGL one, to read the pixels it draws
(and so that many viewers don't use up the page's WebGL contexts). It doesn't use OpenSeadragon's controls or plugins.


## Development and publishing

```bash
cd webapp
npm start                       # then open http://localhost:3000/image-viewer.html: the viewer alone, with generated images
                                # ?edit: the editable regions, &regions=300: many of them
npm test -- --run src/image-viewer
npm run e2e -- e2e/images.spec.js   # after npm run build: the viewer in QA-Board, with a mocked IIIF server
```

The viewer must not import anything from QA-Board: QA-Board adapts it in `webapp/src/viewers/images/`
(`QaboardImageViewer.jsx`: runs, image servers, pixel values, regions of interest).

### Publishing
1. Bump `version` in `src/image-viewer/package.json` ([semver](https://semver.org/): a new major for any breaking
   change of the props), and note the changes in QA-Board's release notes.
2. `npm run build:image-viewer`, then in `build-image-viewer/`: `npm publish --access public` (or
   `--registry https://your-registry/` for a private registry).
3. Check it in a fresh app: `npm install @qaboard/image-viewer openseadragon`, then render a viewer.
