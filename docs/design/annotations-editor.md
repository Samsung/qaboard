# The annotations' editor, and annotations in time (sounds, videos)

`annotations.md` has the data model, permissions and API. This page is about marking: how the editor works on images, sounds and
videos, and the contract between its parts.

**What it's for.** People mark what matters for a review or a test: a few regions with why, or a few hundred boxes. It must be
fast enough for that, and learnt without a manual. Still not a labeling tool (no masks, tracks, queues): `annotations.md`.

## Regions in time: `interval`
`{type: 'interval', start, end, x?, y?, w?, h?, image_width?, image_height?}`
- **`start`, `end`**: seconds from the start of the file, floats, `0 <= start < end`, kept to the microsecond (6 decimals). The
  end is excluded: a video's frame `n` is `[time of n, time of n+1)`, so "one frame" is an interval too, and there are no instants.
- **`x, y, w, h`**: where in the picture, for videos, like a `bbox`: integers in the video's pixels as shown (its rotation applied). All
  four or none. Without: the whole picture. A `bbox` on a video (no times) is about the whole video.
- One box per interval: it doesn't follow what moves. Another interval does.
- `PATCH` merges, like for a `bbox`: `{region: {end: 15}}` changes the end only. `x, y, w, h` all null takes the box off. A region's
  type never changes.
- No migration: `annotations.region` and `collection_members.region` are JSON with a `type`, and clients skip the types they don't know.

**What it's called everywhere**
- In words (`area_label`, when it has no labels): `0:12.4–0:15` (minutes:seconds, up to 3 decimals without trailing zeros, hours when there are some), then the box's
  usual words: `0:12.4–0:15, 800×600 at (2000, 1000)`.
- As a key and in addresses (`region_text`, `member_key`): `12.4-15s`, with a box `12.4-15s,x,y,w,h`. A `bbox` stays `x,y,w,h`. Numbers without trailing zeros.
- Same area (`area_rank`): the same annotation, else the same `region_text`.

**In runs**: `context.annotation['region']` is `{'type': 'interval', 'start': 12.4, 'end': 15.0}` with the box when there's one, and `start_run(input, region={'start': 12.4, 'end': 15.0})` takes the same.

## Marking: how it works
The same words, keys and props for the three viewers. The app decides (sets, saving, undo, labels); viewers only draw and tell.

**Draw many** (`R`). Drawing stays on until `R` or `Esc`, also on the next inputs. While drawing, a drag draws wherever it starts, but on
the handles of the region just drawn, that stay there to adjust it. A click selects.
**Say what it is, right there.** A field opens next to the region just drawn: type, `Enter`. `Enter` saves the text as it is typed, new label or not: it never turns "car" into "car-truck".
`Tab` takes the first suggestion, the arrows any. What's marked in the list is what's saved, also when people leave the field by drawing the next region. `Enter` alone uses the last label again.
A digit typed first is a label's key, or the start of one ("50 Hz hum"): it waits half a second for what comes next. Labels are also
on `1`–`9`: of the region selected, or, when none is, of the next regions (they're then drawn with it, no field opens), or of those ticked on the input shown. The same key twice does it once. The numbers don't move during a visit: labels used are added after the others.
**Nothing is lost, nothing gets in the way.** Changes show at once and are saved. A quiet line says what was done, with Undo. Toasts are for errors, and for what people should know (someone else's set, a conflict).
`Ctrl+Z`, `Ctrl+Shift+Z`. Draw again right away: what was typed is saved.
When the server can't be reached, changes stay on the screen, are sent again (`keepTrying.js`), and the line says how many wait. The page warns before it's closed.
**What isn't saved yet is kept apart from what the server said** (`pendingAnnotations.js`), and laid over it when shown: an answer that left the server before a change can't undo it on the screen. It's by project and
outlives the viewer. Changes to a region are sent one after the other, each from the version the server has.
**The keys are always for the viewer.** What had the focus may go away (a region deleted, a field saved): the focus goes back to the dialog (`InputViewer.jsx`), never to the page.
**Go through inputs without leaving the keyboard**: `PageDown`, `PageUp` always go to the next and previous input, `j` `k` on images too (players have their own `k`). `←` `→` go there too, unless a region is selected: they move it. On sounds and videos the arrows only go through time.
**A drag never moves what isn't selected**, and draws over whatever is there while drawing: the most common complaint about such editors.

| | Image | Sound | Video |
|---|---|---|---|
| Draw | `R`, drag | `R`, drag on the waveform or the track | `R`, drag on the picture: the frame shown; on the track: a time |
| Start / end at the playhead | | `I` starts a new one, `O` ends it. Paused inside the region selected, they trim it | the same |
| Move | drag, arrows (`Shift`: 10) | drag, arrows (about a pixel; `Shift`: ten) | drag; arrows move the box |
| Resize it | its handles, `Alt`+arrows | its ends, `Alt`+`←` `→` for its end | its handles, `Alt`+arrows |
| Play it | | `Space` plays, `L` loops it | `Space`, `L` |

Shared: `[` `]` previous / next region, `Enter` its label, `Del`, `Ctrl+D` or `Alt`+drag a copy, `Ctrl+C` / `Ctrl+V` (also on another input), `z` shows it large, `1`–`9` labels, `Shift`+click ticks it, `Esc` unselects, then stops drawing.
On images: `Shift` while drawing: a square, while resizing: same proportions; `Alt`: from the center; `Space`: moves what's being drawn, or pans; `o` hides the outlines.
A click where several are stacked: the smallest first, then the next one. `Ctrl`+drag draws one without turning drawing on. While drawing, two clicks make a region too, like a drag.
On sounds and videos: `Shift`+`Space` plays the selected region once, `Shift`+`I` `Shift`+`O` go to its start and end.
What people have in their fingers from CVAT, Label Studio, Roboflow, Figma and Frame.io was kept where they agree: digits for labels, `Enter` in the field, `Ctrl+D`, `I` `O`.

## The viewers' props
`ImageViewer`, `AudioViewer` and `VideoCompare` take the same ones. All are optional: without `onRegionCreate`, nobody draws.

```js
editableRegions: [{
  id, label?, description?, color?, readOnly?, layer?: {label, owner?}, ticked?: bool,
  x?, y?, w?, h?, imageWidth?, imageHeight?,      // in its image's pixels
  start?, end?,                                   // seconds; without: the whole duration
}]
selectedRegion: id | null            onRegionSelect(id | null)
hoveredRegion: id | null             onRegionHover(id | null)        // both ways: the panel's list and the viewer
drawing: bool                        onDrawingChange(bool)           // stays on after a drawing (the app decides)
drawingLabel: {text, color?} | null                                  // what the next region will be: shown at the pointer
onRegionCreate({x, y, w, h, imageWidth, imageHeight, start?, end?} | {start, end}) => id | null     // the id, at once
onRegionChange(id, {x, y, w, h} and/or {start, end}, {reason: 'move' | 'resize' | 'nudge'})     // finished, not while dragging
onRegionDelete(id)
onRegionDuplicate(id, {x, y, w, h} | {start, end}) => id | null      // where the copy goes
onRegionCopy(id), onRegionPaste({time?}) => bool                     // the app has the clipboard
onRegionToggle(id)                                                   // Shift+click: ticks it
onRegionEdit(id)                                                     // Enter, double-click: focus its label field
onRegionLabelKey(1..9) => bool                                       // true: the app used the key
onUndo(), onRedo()
renderSelectedRegion(region) => ReactNode                            // shown next to the selected region, out of its way, hidden while dragging
focusRegion: {id, nonce} | null                                      // zoom (or seek) to it, when the object changes
// sounds and videos
onMedia({duration, snap(time) => time, frameAt(time) => number | null})     // once known: typed and pasted times are in the file, on its frames
onMarkingChange(bool)                                                // a start waits for its end: Esc is for it
pageKeys: bool                                                       // the viewer's keys work from anywhere in the page
```
- **A nudge** (arrows) is sent once people stop, and at once when anything else happens: another key, a click, unmount.
- **What the app shows next to the region** is a DOM node of the app: keys typed in its fields aren't the viewer's. The viewer places it (below, else above, else beside; within the
  viewer), and doesn't let its pointer events draw or pan.
- **The surface.** What edits boxes over a picture (`image-viewer/regionEditor.jsx`) doesn't know OpenSeadragon nor videos, but this:
  `{subscribe(listener) => unsubscribe, getTransform() => {origin: {x, y}, scale} | null, zoomAt(clientX, clientY, direction), panBy(dx, dy)}`, in CSS pixels of the editor's element.
- **The track** (`viewers/timeline/`): intervals along a time axis, under a waveform or a video's controls. Standalone, like the viewers.

## Where things are
| | |
|---|---|
| `webapp/src/inputs/useAnnotationEditor.js` | what's selected, drawn into, labels' keys, clipboard: makes the viewers' props |
| `webapp/src/inputs/pendingAnnotations.js`, `keepTrying.js` | what isn't saved yet, and sending it: once, in order, until it's saved |
| `webapp/src/inputs/useAnnotations.js` | what's said of it, conflicts, undo and redo |
| `webapp/src/inputs/RegionLabel.jsx`, `labelKeys.js` | the label field, its suggestions, the keys 1-9 |
| `webapp/src/image-viewer/regionEditor.jsx`, `regionEditing.js` | boxes over a picture, and their geometry |
| `webapp/src/viewers/timeline/` | intervals over time |
| `backend/backend/inputs/annotations.py` (`clean_region`) | what a region can be |
| `qaboard/matching.py`, `webapp/src/utils/runArea.js` | what an area is called, and which is the same |
