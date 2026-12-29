"""
What a folder input is (`use_parent_folder`: a sequence, a recording with several cameras, a slice of a test set), from
its files' names, and what to show of it. The one rule for the server's folders and buckets (backend/backend/inputs/folders.py)
and for the previews that runs send (input_previews.py).

`describe(listing)` reads names only, never files: `listing(path)` gives a folder's Listing, `path` from the folder
("" for itself). `choose(folder, read)` then looks at a few pictures, at a small size, to pick the one that shows it.

Bounded: at most MAX_ENTRIES names per folder and in all MAX_TOTAL, in MAX_FOLDERS folders, MAX_DEPTH levels down; TRIES
pictures looked at, and 1 to 3 more to tell a sequence from numbered photos. A folder with more files is `truncated`: "20,000+".

- Pictures beside the images aren't what to show: masks, depth, labels, calibration... (ASIDE), unless there's nothing else.
- `cover.jpg`, `thumbnail.png`, `preview.png`...: somebody chose, it wins.
- Raw frames count like images: RAW, and the site's own formats (images.site_extensions: those its readers read or its
  image servers show). So do files of formats nobody knows (`unsure`), when there's nothing else: the folder is "files" if no decoder reads them.
"""
from __future__ import annotations

import os
import re
from dataclasses import asdict, dataclass, field, replace
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable, Iterable, NamedTuple

MAX_ENTRIES = 20_000
MAX_TOTAL = 60_000
MAX_FOLDERS = 40
MAX_DEPTH = 3
# of a folder with many folders, those looked at
SAMPLED_FOLDERS = 12
# the pictures people scrub through on its tile. Odd: the middle one, tried first as cover, is among them
FRAMES = 9
TRIES = 4

SEQUENCE, CAMERAS, VIEWS, FOLDERS, IMAGES, VIDEOS, FILES, EMPTY = 'sequence', 'cameras', 'views', 'folders', 'images', 'videos', 'files', 'empty'
UNREADABLE = 'unreadable'
# several pictures say more than one: they're shown side by side, at most this many
MOSAICS = {CAMERAS: 6, VIEWS: 4, FOLDERS: 4, IMAGES: 4, VIDEOS: 4}

PICTURES = {'.jpg', '.jpeg', '.png', '.webp', '.bmp', '.gif', '.avif', '.tif', '.tiff', '.ppm', '.pgm', '.pnm', '.tga', '.jp2'}
VIDEO_FILES = {'.mp4', '.mov', '.avi', '.mkv', '.webm', '.m4v', '.mpg', '.mpeg', '.wmv', '.flv', '.ts', '.mts', '.m2ts', '.3gp', '.ogv'}
RAW = {'.raw', '.dng', '.nef', '.nrw', '.cr2', '.cr3', '.arw', '.srw', '.raf', '.orf', '.rw2', '.pef', '.exr', '.hdr', '.pfm',
       '.heic', '.heif', '.jxl', '.dpx', '.fits', '.dcm', '.yuv', '.nv12', '.nv21', '.p010'}
# never pictures: no decoder is asked
OTHERS = {'', '.txt', '.log', '.json', '.jsonl', '.ndjson', '.yaml', '.yml', '.csv', '.tsv', '.md', '.xml', '.html', '.htm', '.ini', '.toml',
          '.cfg', '.conf', '.pdf', '.srt', '.vtt', '.py', '.sh', '.ipynb', '.c', '.cc', '.cpp', '.h', '.js', '.ts.map', '.zip', '.gz', '.tgz',
          '.tar', '.bz2', '.xz', '.7z', '.zst', '.wav', '.mp3', '.flac', '.ogg', '.m4a', '.aac', '.opus', '.pcd', '.ply', '.las', '.laz', '.obj',
          '.stl', '.glb', '.gltf', '.npz', '.pkl', '.pickle', '.pt', '.pth', '.onnx', '.h5', '.hdf5', '.parquet', '.db', '.sqlite', '.bag', '.mcap',
          '.rrd', '.md5', '.sha1', '.sha256', '.lock', '.tmp', '.bak'}
KNOWN_FILES = PICTURES | VIDEO_FILES | RAW | OTHERS - {''}

COVER_NAMES = {'cover', 'thumbnail', 'thumb', 'preview', 'poster', 'folder'}
# words of the files and folders that come with images: they aren't what the input looks like
ASIDE = {
  'mask', 'masks', 'seg', 'segm', 'segmentation', 'segmentations', 'semantic', 'semantics', 'instance', 'instances', 'panoptic',
  'label', 'labels', 'annotation', 'annotations', 'anno', 'annos', 'annot', 'gt', 'groundtruth',
  'depth', 'depths', 'disparity', 'disparities', 'disp', 'flow', 'flows', 'normals', 'confidence',
  'calib', 'calibration', 'calibrations', 'checkerboard', 'chessboard', 'intrinsic', 'intrinsics', 'extrinsic', 'extrinsics', 'pose', 'poses',
  'lidar', 'velodyne', 'pointcloud', 'pointclouds', 'imu', 'alpha', 'matte', 'mattes', 'trimap', 'trimaps', 'heatmap', 'heatmaps',
  'thumbs', 'thumbnails',
}
# words of folders that are each a camera, or a sensor
CAMERA_WORDS = {
  'cam', 'camera', 'image', 'sensor', 'left', 'right', 'front', 'back', 'rear', 'side', 'top', 'bottom', 'wide', 'tele', 'ultrawide', 'uw',
  'main', 'fisheye', 'mono', 'stereo', 'rgb', 'color', 'colour', 'gray', 'grey', 'ir', 'nir', 'infra', 'infrared', 'thermal',
}
# the camera in the name of a file: cam0_000123.png, left_12.jpg, front-left.jpg
CAMERA_IN_NAME = re.compile(
  r'(?:^|[^a-z0-9])((?:cam|camera|sensor)[_-]?\d{1,2}|(?:front|rear|back|side)(?:[_-](?:left|right|wide|tele))?|left|right|wide|tele|ultrawide|fisheye|thermal|rgb|n?ir)'
  r'(?=[^a-z0-9]|$)', re.IGNORECASE)
MAX_CAMERAS = 24

DIGITS = re.compile(r'(\d+)')
WORDS = re.compile(r'[A-Z]?[a-z]+|[A-Z]+(?![a-z])')


class Listing(NamedTuple):
  files: list[str]
  folders: list[str]
  truncated: bool = False


@dataclass
class Folder:
  kind: str = EMPTY
  # how many frames, images, videos or files; of cameras, views and folders: how many of them
  count: int = 0
  truncated: bool = False
  # frames of each camera, about
  each: int = 0
  # of what: the extension of the files counted, e.g. ".raw"
  format: str = ''
  # nobody knows this format: a decoder may
  unsure: bool = False
  # a file named so by somebody
  cover: str | None = None
  # the first picture, in the order of the names
  first: str | None = None
  # what to try as cover, the likeliest first: (path, the one after it in a sequence or None)
  candidates: list[tuple[str, str | None]] = field(default_factory=list)
  # what the tile goes through: (path, its name for people: a file's, a camera's)
  frames: list[tuple[str, str]] = field(default_factory=list)
  # of cameras and views: their pictures at other moments, for when nothing shows at that of `frames`
  moments: list[list[tuple[str, str]]] = field(default_factory=list)

  def to_dict(self) -> dict[str, Any]:
    return asdict(self)

  @classmethod
  def from_dict(cls, data: dict[str, Any]) -> Folder:
    def pairs(items) -> list[tuple[str, Any]]:
      return [(a, b) for a, b in items]
    folder = cls(**data)
    # JSON has no tuples
    folder.candidates, folder.frames, folder.moments = pairs(folder.candidates), pairs(folder.frames), [pairs(m) for m in folder.moments]
    return folder

  def mosaic(self) -> list[str]:
    """The pictures to show side by side; [] when one says as much (frames of a sequence look alike) or somebody chose"""
    limit = MOSAICS.get(self.kind, 0)
    paths = [path for path, _ in (self.frames if self.kind in (CAMERAS, VIEWS) else spread(self.frames, limit))][:limit]
    return paths if len(paths) > 1 and not self.cover else []


def natural_key(name: str) -> list[Any]:
  """frame_2 before frame_10"""
  return [(1, int(part), part) if i % 2 else (0, part.lower(), part) for i, part in enumerate(DIGITS.split(name))]


def extension(name: str) -> str:
  return os.path.splitext(name)[1].lower()


def words(name: str) -> set[str]:
  """The words of a name: 'gtFine' => gt, fine; 'cam_0' => cam"""
  found = [word.lower() for word in WORDS.findall(name)]
  return {*found, *(a + b for a, b in zip(found, found[1:]) if a + b in ('groundtruth', 'pointcloud', 'pointclouds'))}


@lru_cache(maxsize=4096)
def _aside(pattern: str) -> bool:
  return not ASIDE.isdisjoint(words(pattern))


def is_aside(name: str) -> bool:
  # thousands of frames have the same words
  return _aside(DIGITS.sub('#', name))


def spread(items: list, n: int) -> list:
  """At most n of the items, evenly spaced, the first and the last included"""
  if len(items) <= n or n < 2:
    return items[:n] if n > 0 else []
  return [items[round(i * (len(items) - 1) / (n - 1))] for i in range(n)]


def list_folder(root: str | Path, allowed: Callable[[str], bool] | None = None) -> Callable[[str, int], Listing | None]:
  """
  listing() for a folder of this machine. Reads its entries, and no file: known file names aren't even stat'ed when they
  are links. `allowed(path)`: asked about folders that are links, which may lead anywhere.
  """
  def listing(path: str, limit: int) -> Listing | None:
    folder = os.path.join(root, path) if path else str(root)
    files, folders, truncated = [], [], False
    try:
      with os.scandir(folder) as entries:
        for entry in entries:
          if entry.name.startswith('.'):
            continue
          if len(files) + len(folders) >= limit:
            truncated = True
            break
          if extension(entry.name) in KNOWN_FILES:
            files.append(entry.name)
            continue
          try:
            is_folder = entry.is_dir()
            if is_folder and allowed is not None and entry.is_symlink() and not allowed(entry.path):
              continue
          except OSError:
            continue
          (folders if is_folder else files).append(entry.name)
    except OSError:
      return None
    return Listing(files, folders, truncated)
  return listing


@dataclass
class _Found:
  """What a folder, or one below it, has to show: its main files, in order, by their paths from the input"""
  kind: str = EMPTY
  files: list[str] = field(default_factory=list)
  truncated: bool = False
  unsure: bool = False
  cover: str | None = None
  # pictures of other formats, for when no decoder reads the main files
  fallback: list[str] = field(default_factory=list)
  # of cameras, views and folders: (name, what it has)
  parts: list[tuple[str, _Found]] = field(default_factory=list)
  parts_count: int = 0
  # a folder with files, none to show
  other_files: int = 0


def describe(listing: Callable[[str, int], Listing | None]) -> Folder:
  """What the folder is, from the names of its files (see the module)"""
  budget = {"entries": MAX_TOTAL, "folders": MAX_FOLDERS}

  def bounded(path: str) -> Listing | None:
    if budget["folders"] <= 0 or budget["entries"] <= 0:
      return Listing([], [], True)
    budget["folders"] -= 1
    found = listing(path, min(MAX_ENTRIES, budget["entries"]))
    if found is not None:
      budget["entries"] -= len(found.files) + len(found.folders)
    return found

  root = bounded('')
  if root is None:
    return Folder(UNREADABLE)
  return _folder(_look('', root, bounded, MAX_DEPTH))


def _folder(found: _Found) -> Folder:
  if found.parts:
    parts = spread(found.parts, FRAMES)
    # the same moment for all, the middle first
    frames, *moments = [[(part.files[int(len(part.files) * at)], name) for name, part in parts] for at in (0.5, 0.25, 0.75)]
    together = found.kind in (CAMERAS, VIEWS)
    return Folder(found.kind, count=found.parts_count, truncated=found.truncated, each=max(len(part.files) for _, part in found.parts),
                  format=extension(frames[0][0]), unsure=all(part.unsure for _, part in found.parts), cover=found.cover, first=found.parts[0][1].files[0],
                  # the first camera at each moment, then the others
                  candidates=[(path, None) for path in dict.fromkeys(path for path, _ in ([m[0] for m in (frames, *moments)] if together else []) + frames)],
                  frames=frames, moments=[m for m in moments if m != frames] if together else [])
  if not found.files:
    return Folder(FILES if found.other_files else EMPTY, count=found.other_files, truncated=found.truncated, cover=found.cover, first=found.cover)
  files = found.files
  indexes = spread(list(range(len(files))), FRAMES)
  frames = [(files[i], files[i].rsplit('/', 1)[-1]) for i in indexes]
  if found.kind == SEQUENCE:
    # the middle first: the start and the end are often black, a slate, a chart
    middle = len(indexes) // 2
    order = [*dict.fromkeys(indexes[i] for i in (middle, middle // 2, middle + (len(indexes) - middle) // 2, 1, 0))]
  else:
    order = spread(indexes, 4)
  candidates = [(files[i], files[i + 1 if i + 1 < len(files) else i - 1] if found.kind == SEQUENCE else None) for i in order]
  return Folder(found.kind, count=len(files), truncated=found.truncated, format=extension(files[0]), unsure=found.unsure, cover=found.cover, first=files[0],
                candidates=[*candidates[:TRIES], *((path, None) for path in found.fallback)], frames=frames)


def _look(path: str, here: Listing, listing: Callable[[str], Listing | None], depth: int) -> _Found:
  found = _files(path, here)
  enough = len(found.files) >= 2 and not found.unsure
  if enough or depth <= 0 or not here.folders:
    return found
  folders = sorted(here.folders, key=natural_key)
  below = _folders(path, [f for f in folders if not is_aside(f)], listing, depth)
  if below is None and not found.files:
    below = _folders(path, [f for f in folders if is_aside(f)], listing, depth)
  if below is not None and found.files and (below.unsure or (below.parts and all(part.unsure for _, part in below.parts))):
    return found  # 0001.raw, and 0001/0001.cfg: nobody knows the format of what's below
  if below is None or not (below.files or below.parts):
    if not found.files and below is not None:
      found.other_files += below.other_files
      found.truncated = found.truncated or below.truncated
    return found
  if found.files and not found.unsure:
    below.fallback = [*found.files, *below.fallback][:2]
  below.cover = found.cover or below.cover
  return below


def _folders(path: str, names: list[str], listing: Callable[[str], Listing | None], depth: int) -> _Found | None:
  """What the folders `names` of `path` have to show: one folder's, or each one's as a camera, a view or a folder"""
  if not names:
    return None
  looked = names if len(names) <= MAX_CAMERAS else spread(names, SAMPLED_FOLDERS)
  parts, other_files, truncated = [], 0, False
  for name in looked:
    inside = f"{path}/{name}" if path else name
    here = listing(inside)
    if here is None:
      continue
    part = _look(inside, here, listing, depth - 1)
    truncated = truncated or part.truncated
    if part.files or part.parts:
      parts.append((name, part))
    else:
      other_files += part.other_files
  if not parts:
    return _Found(other_files=other_files, truncated=truncated)
  # files nobody can name count only when no folder has better
  sure = [part for part in parts if not part[1].unsure]
  parts = sure or parts
  if len(parts) == 1:
    return parts[0][1]
  for _, part in parts:
    if part.parts and not part.files:
      # cameras in one of several folders: its first camera's frames stand for it
      part.files = part.parts[0][1].files
  labels = [name for name, _ in parts]
  if len(looked) == len(names) and all(not CAMERA_WORDS.isdisjoint(words(name)) for name in labels):
    kind = CAMERAS
  elif len(looked) == len(names) and len({DIGITS.sub('#', name) for name in labels}) == len(labels) and _same_files([part for _, part in parts]):
    kind = VIEWS
  else:
    kind = FOLDERS
  # those not looked at count: a dataset of 500 scenes is 500 folders
  count = len(parts) if len(looked) == len(names) else len(names)
  return _Found(kind, truncated=truncated and kind != FOLDERS, parts=parts, parts_count=count, cover=next((p.cover for _, p in parts if p.cover), None) if kind != FOLDERS else None)


def _same_files(parts: list[_Found]) -> bool:
  """noisy/0001.png and clean/0001.png: the same names in each folder, 2 at least (scene_1/, scene_2/... are folders)"""
  names = [{os.path.splitext(file.rsplit('/', 1)[-1])[0] for file in part.files} for part in parts]
  common = set.intersection(*names)
  return len(common) >= 2 and all(len(common) >= 0.8 * len(some) for some in names)


def _files(path: str, here: Listing) -> _Found:
  """What the files right in a folder are, its folders aside"""
  from .images import site_extensions
  by_kind: dict[str, list[str]] = {'picture': [], 'raw': [], 'video': [], 'unknown': []}
  raw = RAW | site_extensions()
  cover = None
  for name in here.files:
    suffix = extension(name)
    if suffix in PICTURES:
      if os.path.splitext(name)[0].lower() in COVER_NAMES:
        cover = name if cover is None else min(cover, name)
        continue
      by_kind['picture'].append(name)
    elif suffix in raw:
      by_kind['raw'].append(name)
    elif suffix in VIDEO_FILES:
      by_kind['video'].append(name)
    elif suffix not in OTHERS:
      by_kind['unknown'].append(name)
  if any(by_kind[kind] for kind in ('picture', 'raw', 'video')):
    shown = {kind: [name for name in names if not is_aside(name)] for kind, names in by_kind.items()}
    if any(shown[kind] for kind in ('picture', 'raw', 'video')):
      by_kind = shown
    elif here.folders:
      # only masks, a calibration chart...: the folders may have the images
      by_kind = {**by_kind, 'picture': [], 'raw': [], 'video': []}
  pictures, raws, videos, unknown = by_kind['picture'], by_kind['raw'], by_kind['video'], by_kind['unknown']

  def at(names: Iterable[str]) -> list[str]:
    return [f"{path}/{name}" if path else name for name in names]

  # what the folder is made of: frames in raw with a picture or two aside are raw frames
  if len(raws) >= 2 and len(pictures) * 2 < len(raws):
    main, others = raws, pictures
  elif len(pictures) >= 2 or (pictures and not videos and len(pictures) >= len(raws)):
    main, others = pictures, raws
  elif videos:
    main, others = videos, pictures
  else:
    main, others = raws or pictures, []
  found = _Found(truncated=here.truncated, cover=at([cover])[0] if cover else None, other_files=len(here.files))
  if not main and unknown and not cover:
    # one format, the most common: a site's own maybe
    by_format: dict[str, list[str]] = {}
    for name in unknown:
      by_format.setdefault(extension(name), []).append(name)
    main = max(by_format.values(), key=len)
    found.unsure = True
  if not main:
    return found
  main.sort(key=natural_key)
  found.fallback = at(sorted(others, key=natural_key)[:2])
  if main is videos:
    found.kind, found.files = VIDEOS, at(main)
    return found
  cameras = _cameras(main)
  if cameras:
    found.kind = CAMERAS
    found.parts = [(name, _Found(SEQUENCE, at(files), here.truncated, found.unsure)) for name, files in cameras]
    found.parts_count = len(cameras)
    # as many as it takes to not look in the folders
    found.files = at(main)
    return found
  frames = _sequence(main, here.truncated)
  found.kind, found.files = (SEQUENCE, at(frames)) if frames else (IMAGES, at(main))
  return found


def _cameras(names: list[str]) -> list[tuple[str, list[str]]]:
  """[(camera, its files)] when every name says its camera: cam0_0001.png, cam1_0001.png, or front.jpg, left.jpg"""
  by_camera: dict[str, list[str]] = {}
  for name in names:
    match = CAMERA_IN_NAME.search(os.path.splitext(name)[0])
    if match is None:
      return []
    by_camera.setdefault(match.group(1).lower(), []).append(name)
    if len(by_camera) > MAX_CAMERAS:
      return []
  sizes = [len(files) for files in by_camera.values()]
  return sorted(by_camera.items(), key=lambda item: natural_key(item[0])) if len(sizes) >= 2 and max(sizes) <= 2 * min(sizes) else []


def _sequence(names: list[str], truncated: bool) -> list[str]:
  """
  The numbered frames among the names (in natural order), [] when they aren't a sequence: 3 at least, named alike but
  for a number that goes up by about the same step, or a time. Photos picked in a dataset have numbers with gaps.
  """
  by_pattern: dict[str, list[str]] = {}
  for name in names:
    by_pattern.setdefault(DIGITS.sub('#', name), []).append(name)
  pattern, frames = max(by_pattern.items(), key=lambda item: len(item[1]))
  if '#' not in pattern or len(frames) < 3 or len(frames) < 0.6 * len(names):
    return []
  if truncated:
    # we have some of the names: their gaps say nothing
    return frames
  numbers = [[int(n) for n in DIGITS.findall(name)] for name in frames]
  # the number that counts frames: the one that changes the most
  column = max(range(len(numbers[0])), key=lambda i: len({row[i] for row in numbers}))
  values = sorted({row[column] for row in numbers})
  if len(values) < 0.5 * len(frames):
    return []
  if values[0] >= 10 ** 9 or len(numbers[0]) >= 5:
    return frames  # timestamps: 1403636579763555584.png, 2024-03-01_12-30-05.png
  steps = sorted(b - a for a, b in zip(values, values[1:]))
  usual = steps[len(steps) // 2]
  regular = sum(1 for step in steps if step <= 1.5 * usual)
  gaps = values[-1] - values[0] > 3 * usual * len(values)
  return frames if regular >= 0.7 * len(steps) and not gaps and (usual <= 2 or steps.count(usual) >= 0.6 * len(steps)) else []


# Looking at the pictures. Images are PIL's, small: the server's are its thumbnails.

# a picture under these is black, or flat: another is tried
ENOUGH_CONTRAST = 12.0
ENOUGH_LIGHT = 40.0
# How alike two images in a row are (the correlation of their light). Measured: frames of drives at 25 fps, 0.72 and more for
# 95% of them, and still 0.4 five frames apart; unrelated photos, 0.05, less than 0.46 for 95%. In between: a second pair.
SURELY_FRAMES = 0.75
SURELY_PHOTOS = 0.3


def _light(image, size: tuple[int, int]) -> list[int]:
  """The light of the image's pixels, 0 to 255, once reduced to `size` (runs may not have numpy)"""
  from .thumbnails import to_8bit_rgb
  return list(to_8bit_rgb(image).convert('L').resize(size).tobytes())


def _spread_of(values: list[int]) -> float:
  """Their standard deviation"""
  mean = sum(values) / len(values)
  return (sum((value - mean) ** 2 for value in values) / len(values)) ** 0.5


def interest(image) -> tuple[bool, float]:
  """(good enough to show the folder, how much there is to see): a black, white or flat frame isn't"""
  light = sorted(_light(image, (64, 48)))
  # a timestamp or a few hot pixels on black aren't something to see
  aside = len(light) // 50
  contrast = _spread_of(light[aside:-aside])
  return contrast >= ENOUGH_CONTRAST and light[-aside] >= ENOUGH_LIGHT, contrast


def likeness(a, b) -> float:
  """How much two images look like frames one after the other, up to 1: light and dark at the same places. -1: not the same shape"""
  if abs(a.width / a.height - b.width / b.height) > 0.03 * a.width / a.height:
    return -1.0
  first, second = _light(a, (24, 18)), _light(b, (24, 18))
  spreads = _spread_of(first), _spread_of(second)
  if min(spreads) < 2:
    return 1.0  # flat: nothing to compare
  means = sum(first) / len(first), sum(second) / len(second)
  together = sum((x - means[0]) * (y - means[1]) for x, y in zip(first, second)) / len(first)
  return together / (spreads[0] * spreads[1])


def _are_photos(folder: Folder, path: str, image, read: Callable[[str], Any]) -> bool:
  """Whether a numbered sequence is in fact photos that have nothing to do with each other: 1 picture more to read, or 3"""
  pairs = dict(folder.candidates)
  following = pairs.get(path)
  other = read(following) if following else None
  if other is None:
    return False
  first = likeness(image, other)
  if first >= SURELY_FRAMES or first < SURELY_PHOTOS:
    return first < SURELY_PHOTOS
  elsewhere = next(((a, b) for a, b in folder.candidates if b and not {a, b} & {path, following}), None)
  a, b = (read(elsewhere[0]), read(elsewhere[1])) if elsewhere and elsewhere[1] else (None, None)
  return a is not None and b is not None and (first + likeness(a, b)) / 2 < 0.5


def choose(folder: Folder, read: Callable[[str], Any], compare: Callable[[str], bool] = lambda path: True) -> tuple[Folder, str | None]:
  """
  (the folder, the picture that shows it or None). `read(path)`: a small PIL image, None when nothing reads the file.
  A sequence whose frames don't look alike is a set of numbered photos: its kind changes. `compare(path)`: whether
  reading the next pictures for that is worth it.
  """
  if folder.cover and read(folder.cover) is not None:
    return folder, folder.cover
  best = None
  refused: dict[str, int] = {}
  for path, _ in folder.candidates[:TRIES + 2]:
    # nothing reads this format: asked twice at most
    if refused.get(extension(path), 0) >= 2:
      continue
    image = read(path)
    if image is None:
      refused[extension(path)] = refused.get(extension(path), 0) + 1
      continue
    good, score = interest(image)
    if best is None or (good, score) > best[0]:
      best = ((good, score), path, image)
    if good:
      break
  if best is None:
    return (Folder(FILES, count=folder.count, truncated=folder.truncated, format=folder.format, first=folder.first) if folder.unsure else folder), None
  _, path, image = best
  moment = next((m for m in folder.moments if m[0][0] == path), None)
  if moment:
    folder = replace(folder, frames=moment)
  if folder.kind == SEQUENCE and compare(path) and _are_photos(folder, path, image, read):
    folder = replace(folder, kind=IMAGES)
  return folder, path


# (x, y, width, height) of each picture, in fractions of the mosaic
Layout = list[tuple[float, float, float, float]]


def _rows(*counts: int) -> Layout:
  """Rows of so many pictures each"""
  return [(i / n, row / len(counts), 1 / n, 1 / len(counts)) for row, n in enumerate(counts) for i in range(n)]


LAYOUTS: dict[int, list[Layout]] = {
  2: [_rows(2), _rows(1, 1)],
  3: [[(0, 0, 0.6, 1), (0.6, 0, 0.4, 0.5), (0.6, 0.5, 0.4, 0.5)], _rows(1, 1, 1), _rows(1, 2), _rows(3)],
  4: [_rows(2, 2), _rows(1, 1, 1, 1), _rows(4)],
  5: [_rows(2, 3), _rows(1, 2, 2)],
  6: [_rows(3, 3), _rows(2, 2, 2)],
}


def mosaic(images: list[Any], width: int, height: int, gap: int = 4):
  """The images side by side, cropped to fill their place, in the layout that crops them the least"""
  from PIL import Image, ImageOps
  from .thumbnails import to_8bit_rgb
  images = [to_8bit_rgb(image) for image in images[:max(LAYOUTS)]]
  if len(images) == 1:
    return images[0]

  def kept(layout: Layout) -> float:
    total = 0.0
    for image, (_, _, w, h) in zip(images, layout):
      place, shape = w * width / (h * height), image.width / image.height
      total += min(place / shape, shape / place)
    return total

  # the first layouts are the nicest: another must crop clearly less
  layouts = LAYOUTS[len(images)]
  best = max(layouts, key=lambda layout: kept(layout) * (1.25 if layout is layouts[0] else 1))
  canvas = Image.new('RGB', (width, height), (28, 33, 39))
  for image, (x, y, w, h) in zip(images, best):
    left, top = round(x * (width + gap)), round(y * (height + gap))
    right, bottom = round((x + w) * (width + gap)) - gap, round((y + h) * (height + gap)) - gap
    canvas.paste(ImageOps.fit(image, (right - left, bottom - top), Image.Resampling.LANCZOS), (left, top))
  return canvas
