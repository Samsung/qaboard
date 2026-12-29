// Files that viewers open by their name, without a `type` in qaboard.yaml. Apart from the viewers (OutputViewer.jsx)
// so that code that only needs the names doesn't load them: run cards show these files for runs created from code
// (runView.js). `qa upload` reads metrics from the same names: is_test_report in qaboard/test_reports.py, is_benchmarks
// in qaboard/benchmarks.py. Change one, change the other.

// Profiles the flame graph viewer reads (flamegraph/formats.js): QA-Board's *flame.json, folded stacks, speedscope,
// Chrome's .cpuprofile, pprof (.pb alone is any protobuf, often a model), gzipped or not. Other names need `type: flame`
export const is_flame_graph = path => /((flame\.json|\.folded|\.collapsed|\.stacks\.txt|\.speedscope\.json|\.cpuprofile|\.pprof)(\.gz)?|\.pb\.gz)$/i.test(path || '');

// JUnit XML test reports: junit.xml, report.junit.xml, Maven's and Gradle's TEST-*.xml
export const is_junit = path => /(^|\/)(junit|[^/]*[._-]junit|TEST-[^/]*)\.xml$/i.test(path || '');

// Test reports, shown by the test viewer (junit/): JUnit XML, go test -json (go-test.json, *.gotest.json), TRX (*.trx),
// CTRF (ctrf-report.json, *.ctrf.json), TAP (*.tap), Allure results in one file (allure-results.json, that `qa upload
// allure-results/` makes). The viewer reads their format from their content (junit/formats.js)
export const is_test_report = path => is_junit(path)
  || /(^|\/)([^/]*[._-])?go-?test\.(json|jsonl|ndjson)$/i.test(path || '')
  || /(^|\/)([^/]*[._-])?ctrf([._-]report)?\.json$/i.test(path || '')
  || /(^|\/)([^/]*[._-])?allure-results\.json$/i.test(path || '')
  || /\.(trx|tap)$/i.test(path || '');

// One of the results Allure's adapters write in allure-results/, <uuid>-result.json: the test viewer opens it, but it
// isn't a test report of the run's (its tiles, Trends): a run has one per test
export const is_allure_result = path => /(^|\/)[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}-result\.json$/i.test(path || '');

// Benchmark files: benchmarks.json, pytest.benchmarks.json, codec-bench.jsonl... Not a bare bench.json: projects had
// files with that name before the viewer. Other names need `type: benchmarks`. Files picked by their name that aren't
// benchmark files are shown as text, as before. Catch2 writes XML. BenchmarkDotNet and `locust --csv locust`
// name their files: Codec.EncodeBenchmarks-report-full-compressed.json, locust_stats.csv
export const is_benchmarks = path => /(^|\/)(([^/]*[._-])?benchmarks?|[^/]*[._-]bench)\.(json|jsonl|ndjson|xml)$/i.test(path || '')
  || /-report-(full|brief)(-compressed)?\.json$|(^|\/)([^/]*[._-])?locust_stats\.csv$/i.test(path || '');

// Conversations with LLMs, shown by the transcript viewer (transcript/): transcript.json, agent.transcript.jsonl...
// Inspect's logs have names of their own (<date>_<task>_<id>.json): they need `type: transcript`. Files picked by their
// name that aren't conversations are shown as text.
export const is_transcript = path => /(^|\/)([^/]*[._-])?transcripts?\.(json|jsonl|ndjson)$/i.test(path || '');

// Text people read as sentences (notes, transcripts, logs): the text viewer wraps their long lines. In code and tables, a line is a
// line. Files without an extension are often notes or logs.
export const is_prose = path => /(\.(txt|md|markdown|rst|log|out|err)|(^|\/)[^./]+)$/i.test(path || '');

// Patches: shown as text, highlighted as diffs (text.jsx). Runs save their local changes as .qaboard/local-changes.patch
export const is_patch = path => /\.(patch|diff)$/i.test(path || '');

// Audio files, shown by the audio viewer (audio/AudioViewer.jsx). Ogg and WebM videos (.ogv, .webm) are videos.
export const is_audio = path => /\.(wav|mp3|flac|ogg|oga|opus|m4a|aac)$/i.test(path || '');

// Videos the video viewer steps through, frame by frame. Not animated images (.gif, .webp): browsers play them on their own.
export const is_video = path => /\.(mp4|m4v|mov|webm|mkv|ogv)$/i.test(path || '');

// 3D volumes, shown by the volume viewer (volume/VolumeViewer.jsx): NIfTI files and MRC maps, gzipped or not. Other names
// need `type: volume`. Linkers write .map files too: the viewer shows as text those that aren't volumes. JavaScript's
// source maps have names of their own.
export const is_volume = path => /\.(nii|mrc|map)(\.gz)?$/i.test(path || '') && !/\.([cm]?[jt]s|css)\.map(\.gz)?$/i.test(path);
export const is_maybe_volume = path => /\.map$/i.test(path || '');
// What we show without being asked: not a linker's .map
export const is_surely_volume = path => is_volume(path) && !is_maybe_volume(path);

// 2D fields of numbers, shown by the fields' viewer (fields/FieldViewer.jsx): NumPy's arrays, NetCDF, FITS. CNC machines'
// programs are .nc files too: the viewer shows as text those that aren't fields.
export const is_field = path => /\.(npy|npz|nc|nc4|netcdf|fits|fts)(\.gz)?$/i.test(path || '');
export const is_maybe_field = path => /\.nc$/i.test(path || '');

// Images, or numbers (elevations, float arrays): the header says which (tiff-viewer.jsx)
export const is_tiff = path => /\.tiff?$/i.test(path || '');

// Trajectories in TUM's format, what most SLAM tools write, shown by the 6-DoF viewer (slam/). It reads others with
// `type: 6dof/txt` (slam/poses.js). Also is_trajectory in qaboard/trajectories.py
export const is_trajectory = path => /\.tum$/i.test(path || '');
// Ground truths go with a trajectory: truth.tum, stamped_groundtruth.txt, loop_gt.tum, GT_final.txt
export const is_groundtruth_name = path => /ground[-_. ]?truth|(^|[^a-z])(truth|gt)([^a-z]|$)/i.test(path?.split('/').at(-1) || '');

// Robotics recordings, shown by the recording viewer (rerun/RecordingViewer.jsx, the Rerun viewer): MCAP (ROS 2,
// Foxglove's schemas) and Rerun's .rrd. ROS 1 bags and ROS 2's .db3 aren't read: convert them with `mcap convert`.
export const is_recording = path => /\.(mcap|rrd)$/i.test(path || '');

// What happened during a run, a robot's collisions, its planner's errors...: events.jsonl, drive.events.jsonl, shown by the list
// of events (events/EventsList.jsx). Projects had files of that name for something else: the list shows as text those that
// aren't ours. The same names as is_events in qaboard/events.py.
export const is_events = path => /(^|\/)([^/]+\.)?events\.jsonl$/i.test(path || '');

// Tables saved as text, shown by the CSV viewer (csv-viewer.jsx), as curves or as a table: CSV, TSV, and GROMACS's .xvg.
// Other names need `type: csv`. Files that aren't tables are shown as text.
export const is_csv = path => /\.(csv|tsv|xvg)$/i.test(path || '');

// S-parameters over frequency (.s1p, .s2p...), shown by the signals' viewer (signals-viewer.jsx). Version 1 only
// says the number of ports in the name
export const is_touchstone = path => /\.s\d+p$/i.test(path || '');

// Binary files, shown by their viewer (binary-viewer.jsx): what they may be, their bytes, as images and numbers. Of these we're sure
// enough not to download them whole to show them as text. Those that are text after all (.dat) are shown as text.
export const is_binary = path => /\.(bin|dat|dmp|dump|blob|img|rom|fw|elf|axf|so|dylib|dll|exe|o|obj|a|lib|ko|wasm|pyc|class|core|safetensors|gguf|ggml|onnx|tflite|pt|pth|ckpt|pkl|pickle|joblib|pb|npu|parquet|arrow|feather|avro|h5|hdf5|mat|sqlite3?|db3?|bag|pcap|pcapng|zip|gz|tgz|tar|bz2|xz|zst|lz4|7z|jar|whl|apk|yuv|nv12|nv21|i420|yuyv|uyvy|rgb|rgba|bgr|bayer|gray|u8|u16|u32|i8|i16|i32|f16|f32|f64|float|half)$|\.so(\.\d+)+$/i.test(path || '');
// Names that say it's text: no need to look at the first bytes
export const is_surely_text = path => /\.(txt|text|md|markdown|rst|log|out|err|json|jsonl|ndjson|geojson|ya?ml|toml|ini|cfg|conf|env|properties|xml|svg|csv|tsv|xvg|html?|css|m?js|jsx|tsx?|py|ipynb|c|cc|cpp|cxx|h|hpp|hh|rs|go|java|kt|rb|sh|bash|ps1|bat|cmake|mk|sql|patch|diff|tex|srt|vtt|proto|cs|swift|scala|r|jl|lua|pl|php|v|sv|vhdl?|s|asm|tum|map|nc|hex|lock|gitignore)$/i.test(path || '');

// SPICE simulators' raw files, or cameras' images: the header says which (raw-viewer.jsx)
export const is_maybe_spice = path => /\.raw$/i.test(path || '');
