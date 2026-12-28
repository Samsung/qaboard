// Folder inputs (a sequence, several cameras, a slice of a test set) on their tiles and in the viewer: what the server
// says they are (backend/inputs/folders.py), in words, and which frame the pointer is on. Pure functions.
// {kind, count, truncated?, each?, format?, frames: [name]}: `frames` are the pictures `?frame=<place>` gives.

export const folder_header = 'X-QABoard-Folder';

export const parse_folder = header => {
  if (!header) return null;
  try {
    const folder = JSON.parse(header);
    return typeof folder?.kind === 'string' ? folder : null;
  } catch {
    return null;
  }
};

const nouns = {
  sequence: ['frame', 'frames'],
  cameras: ['camera', 'cameras'],
  views: ['view', 'views'],
  folders: ['folder', 'folders'],
  images: ['image', 'images'],
  videos: ['video', 'videos'],
  files: ['file', 'files'],
};

// "240 frames", "20,000+ frames", "4 cameras", "Empty folder". null for a kind we don't know (a newer server)
export const folder_words = folder => {
  if (folder?.kind === 'empty') return 'Empty folder';
  if (folder?.kind === 'unreadable') return 'Folder not readable';
  const noun = nouns[folder?.kind];
  if (!noun) return null;
  return `${folder.count.toLocaleString('en')}${folder.truncated ? '+' : ''} ${noun[folder.count === 1 && !folder.truncated ? 0 : 1]}`;
};

// More of it, for the tooltip: "4 cameras, 120 frames each"
export const folder_details = folder => {
  const label = folder_words(folder);
  if (!label) return 'A folder';
  if (folder.kind === 'empty') return 'An empty folder';
  if (folder.kind === 'unreadable') return 'The server can’t list this folder';
  const each = ['cameras', 'views'].includes(folder.kind) && folder.each > 1 ? `, ${folder.each.toLocaleString('en')} images each` : '';
  const many = folder.truncated ? ' (it has more: QA-Board counts the first ones)' : '';
  return `A folder with ${label}${each}${many}`;
};

// Which of `n` frames the pointer is on, at `x` in a tile that starts at `left`: the first at its left edge, the last at its right
export const frame_at = (x, left, width, n) => !(width > 0) || n < 1 ? 0 : Math.max(0, Math.min(n - 1, Math.floor((x - left) / width * n)));

// The next frame to load: the closest to the pointer's, null when they're all there (or failed)
export const next_to_load = (index, n, done) => {
  for (let distance = 0; distance < n; distance++) {
    for (const i of [index + distance, index - distance]) {
      if (i >= 0 && i < n && !done.has(i)) return i;
    }
  }
  return null;
};

// The viewer: a folder's files, by the folder they're in

const folder_of = name => name.includes('/') ? name.slice(0, name.lastIndexOf('/')) : '';
const stem_of = name => name.slice(name.lastIndexOf('/') + 1).replace(/\.[^.]*$/, '');

// The files of the same kind (`kind_of(name)`), next to `name`: those that previous / next go through
export const siblings_of = (files, name, kind_of) => {
  const kind = kind_of(name);
  const folder = folder_of(name);
  return kind ? files.filter(file => folder_of(file.name) === folder && kind_of(file.name) === kind) : [];
};

// The folders with images: cameras, or masks and depth next to the images. [{folder, label}], [] when it's one, or too
// many for buttons. cam0/data, cam1/data, calibration => cam0, cam1, calibration
const max_groups = 8;
export const image_groups = (files, kind_of) => {
  const folders = [...new Set(files.filter(file => kind_of(file.name) === 'image').map(file => folder_of(file.name)))];
  if (folders.length < 2 || folders.length > max_groups) return [];
  const ends = folders.filter(folder => folder.includes('/')).map(folder => folder.split('/').at(-1));
  return folders.map(folder => {
    const parts = folder.split('/');
    const says_nothing = parts.length > 1 && ends.filter(end => end === parts.at(-1)).length > 1;
    return { folder, label: (says_nothing ? parts.slice(0, -1) : parts).join('/') || 'images' };
  });
};

// The image of another folder at the same moment: named the same (frame_12.jpg and its mask frame_12.png), else at the
// same place in the folder
export const same_moment = (files, name, folder, kind_of) => {
  const images = files.filter(file => folder_of(file.name) === folder && kind_of(file.name) === 'image');
  const named = images.find(file => stem_of(file.name) === stem_of(name));
  if (named) return named.name;
  const siblings = siblings_of(files, name, kind_of);
  const place = siblings.length > 1 ? siblings.findIndex(file => file.name === name) / (siblings.length - 1) : 0;
  return images[Math.round(place * (images.length - 1))]?.name;
};

// The file the viewer shows first: the one on the tile, else what's in the middle of its folder, else the first image, or
// the first file it has a viewer for
export const first_shown = (files, cover, kind_of) => {
  const listed = files.find(file => file.name === cover);
  if (listed) return listed.name;
  const near = cover ? siblings_of(files, cover, kind_of) : [];
  return (near[Math.floor(near.length / 2)]
    ?? files.find(file => kind_of(file.name) === 'image') ?? files.find(file => kind_of(file.name)) ?? files[0])?.name;
};
export { folder_of };
