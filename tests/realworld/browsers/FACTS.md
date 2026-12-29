# Facts about browsers, learnt running QA-Board's web app in them

December 28, 2026. "Engines" are those of `mcr.microsoft.com/playwright:v1.65.1-noble`: Chromium 159.0.8154.6, Firefox 159.0, WebKit 27.2 (build
2388, on Linux: GTK/WPE and GStreamer). **WebKit there isn't Safari**: nothing here was tried on a Mac or an iPhone. "Firefox 162" is Mozilla's
release, 162.0.2 for Linux, driven by the same Playwright (`channel: 'moz-firefox'`).

## Videos
| Fact | How we know |
|---|---|
| After a seek, Firefox's `requestVideoFrameCallback` gives the time asked for as `mediaTime`, not the frame's timestamp. While playing it gives the timestamps. | A 25 fps video seeked to 0.46 s: `mediaTime` 0.4600 in Firefox 159 and 162, 0.4400 in Chromium. |
| The frame it shows is the right one all the same. | `gallery.py` draws a disk that moves by 5.2 px per frame. Its place in the pixels says the frame: right for 9 frames in each of 9 files. |
| WebKit on Linux adds B-frames' delay to `mediaTime`: 0.08 s, 2 frames, for H.264 and HEVC in MP4 and MOV. Not in Matroska, nor for VP8, VP9 and AV1. | Same probe: seeked to 0.46 s, `mediaTime` 0.5400. The disk is where the frame asked for has it. |
| Codecs: Chromium plays H.264 (also 10 bits), VP8, VP9 (also lossless 4:4:4) and AV1, not HEVC nor MPEG-4 part 2. Firefox also plays HEVC. WebKit on Linux plays all of them. | `run.sh --only videos`. Codecs come from the machine for some: Chrome on other computers may play HEVC. |
| **Videos that don't describe their colors have other colors in other browsers.** Guessed for H.264, VP9 and AV1 at 360p and 720p: Chromium takes BT.709 for H.264 at 720p, else BT.601; Firefox BT.709, but BT.601 for AV1 at 360p; WebKit on Linux BT.709 at 720p, BT.601 at 360p. With the colors described (`-colorspace`, `-color_primaries`, `-color_trc`), all agree within 4 levels. | A uniform 220,40,40 encoded 18 ways, read in screenshots: 220,41,40 or 236,58,40 when guessed wrong. To describe them for BT.709: `-vf "scale=out_color_matrix=bt709:out_range=tv" -colorspace bt709 -color_primaries bt709 -color_trc bt709 -color_range tv`. |
| WebKit on Linux doesn't play videos given as `blob:` URLs (the time doesn't move, canvases stay empty), and plays the same files over HTTP. | The frames' probe with `URL.createObjectURL`, then with a server. |

## Sounds
| Fact | How we know |
|---|---|
| In a container without a sound device, Firefox's `AudioContext` stays `suspended`: nothing plays. Chromium's and WebKit's run. | `currentTime` after 1.5 s: 0 in Firefox. With PulseAudio and a null sink, 0.8. `run.sh --sound` installs them. |

## WebGL
| Fact | How we know |
|---|---|
| Headless Firefox has no WebGL without an X display: "AllowWebgl2:false restricts context creation on this system", in the image as it is. Under `xvfb-run`, still headless, it has it (llvmpipe). | `webglcontextcreationerror`. 9 tests of the 3D viewers failed without a display, and pass with one. |

## Loading
| Fact | How we know |
|---|---|
| **WebKit never gives `fetch()` or XHR what `<link rel="preload" as="fetch">` downloaded**: it asks again, whatever the cache headers and credentials. | A server that counts: 2 requests in 12 cases where Chromium and Firefox make 1. Same in the image's MiniBrowser, without Playwright. |
| Chrome can't download a big file twice at once when its cache can't hold it: the second request fails with `ERR_CACHE_WRITE_FAILURE`. Private windows' cache is in memory: Rerun's 75 MB of WebAssembly are too much. | Two recordings side by side: one of the two viewers failed, each time, with nginx's `Cache-Control: immutable`. The e2e tests, where `vite preview` sends no such header, never saw it. |

## Mouse, keys, forms
| Fact | How we know |
|---|---|
| In Firefox, a click on a checkbox's label with Shift, Ctrl, Alt or Cmd held doesn't tick it. | A label, a box, five clicks: only the plain one ticks. The others all tick in Chromium and WebKit. |
| After a click, an element focused by a script isn't `:focus-visible` in Firefox, also when a key called the script. `focus({ focusVisible: true })` says it. | Arrows on the tiles of runs, after a click: no focus ring, and Space opened the run instead of showing the reference. |
| The line where code made with `Function` threw: `<anonymous>:4:16` in Chromium's stacks, `> Function:4:16` in Firefox's, not in WebKit's, whose errors have a `line`. | `error.stack` in a worker. |

## Playwright
| Fact | How we know |
|---|---|
| **Firefox crashes when the page's world and Playwright's both read an element's `ariaLabelledByElements`**, as axe and `getByRole` do: a null write in `GetAttrAssociatedElementsForBindings`, called through an Xray wrapper. Without the property in the page's world, no crash. | Minimal page, Firefox 159 and 162; stack from Firefox 162's minidump and Mozilla's symbols. The web app never reads it. |
| Full screen in Firefox is as large as the screen (1366×768 headless), whatever the viewport. | `window.innerWidth` in full screen. |
| `ControlOrMeta` follows the machine, but Playwright's WebKit says it's a Mac: Monaco then wants Cmd. | `Control+a` in the editor selected nothing. |
| `keyboard.insertText('a\nb')` in Monaco writes the first line twice in Firefox. | The editor's text. |
| WebKit logs requests stopped by a navigation as errors: "... due to access control checks". | Our own server's requests, on the same origin. |
| `clipboard-read` is a permission of Chromium only. Firefox's pages read and write the clipboard without; WebKit's refuse without a click. | "Unknown permission", then `NotAllowedError`. |
