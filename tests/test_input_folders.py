"""What folder inputs are, and which picture shows them (qaboard/input_folders.py)"""
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from qaboard import input_folders as rules
from qaboard.input_folders import Listing, describe


def tree(*paths):
  """A listing of these files, and how many times each folder was listed"""
  folders = {'': ([], [])}
  for path in paths:
    parent = ''
    *parts, name = path.split('/')
    for part in parts:
      inside = f"{parent}/{part}" if parent else part
      if inside not in folders:
        folders[inside] = ([], [])
        folders[parent][1].append(part)
      parent = inside
    if name:
      folders[parent][0].append(name)
  asked = []

  def listing(path, limit):
    asked.append(path)
    files, subfolders = folders[path]
    return Listing(files[:limit], subfolders, len(files) > limit)
  listing.asked = asked
  return listing


def frames(n, pattern='frame_{}.png', start=0):
  # the order of a file system: any
  return [pattern.format(i) for i in sorted(range(start, start + n), key=lambda i: (i * 7919) % 10007)]


class TestKinds(unittest.TestCase):
  def check(self, paths, kind, count, **more):
    folder = describe(tree(*paths))
    self.assertEqual((folder.kind, folder.count), (kind, count), folder)
    for key, value in more.items():
      self.assertEqual(getattr(folder, key), value, key)
    return folder

  def test_a_sequence_in_the_order_people_count(self):
    folder = self.check([*frames(240), 'metadata.yaml'], 'sequence', 240, first='frame_0.png', truncated=False, format='.png')
    self.assertEqual(len(folder.frames), rules.FRAMES)
    self.assertEqual([folder.frames[0][0], folder.frames[-1][0]], ['frame_0.png', 'frame_239.png'])
    # the middle, then others: never the first one first
    self.assertEqual(folder.candidates[0], ('frame_120.png', 'frame_121.png'))
    self.assertNotIn('frame_0.png', [path for path, _ in folder.candidates])
    self.assertEqual(folder.mosaic(), [])

  def test_the_sites_formats_are_images(self):
    """Raws nobody but the site knows, each with files of its own next to it: as many as frames, and listed first"""
    names = [f'{i:04d}' for i in range(6)]
    beside = [f'{name}{suffix}' for name in names for suffix in ('.imgprops', '.hex')]
    inside = [f'{name}/{name}.config' for name in names]
    with mock.patch('qaboard.images.site_extensions', return_value=frozenset({'.hex'})):
      for paths in (beside, beside + inside, [*beside, 'reference.png']):
        self.check(paths, 'sequence', 6, format='.hex', unsure=False, first='0000.hex')
      # what nobody knows below doesn't hide the only frame
      self.check(['a.hex', 'a.imgprops', 'a/a.config'], 'images', 1, format='.hex')

  def test_sequences_have_steps_and_timestamps(self):
    self.check([f'img_{i:05d}.jpg' for i in range(0, 400, 5)], 'sequence', 80)
    self.check([f'{1403636579763555584 + i * 50_000_000 + i % 3 * 1000}.png' for i in range(30)], 'sequence', 30)
    self.check([f'2024-03-01_12-{i // 60:02d}-{i % 60:02d}.png' for i in range(0, 300, 7)], 'sequence', 43)

  def test_photos_are_not_a_sequence(self):
    self.check(['harbor.jpg', 'forest.jpg', 'market.jpg'], 'images', 3)
    # picked in a dataset: numbers with gaps
    folder = self.check([f'{i:012d}.jpg' for i in (139, 285, 632, 724, 776, 785, 802, 872, 885, 1000, 1268, 1296, 5503, 9891)], 'images', 14)
    self.assertEqual(len(folder.mosaic()), 4)
    self.check(['a.jpg'], 'images', 1)

  def test_masks_and_depth_are_not_what_to_show(self):
    folder = self.check([*[f'{d}/{i:04d}.png' for d in ('depth', 'masks', 'rgb', 'gtFine') for i in range(20)], 'calib/board.png'], 'sequence', 20)
    self.assertEqual(folder.candidates[0][0], 'rgb/0010.png')
    folder = self.check([name for i in range(9) for name in (f'{i:04d}.png', f'{i:04d}_mask.png', f'{i:04d}_depth.png')], 'sequence', 9)
    self.assertEqual(folder.first, '0000.png')
    self.check(['calibration.png', *[f'images/{i}.png' for i in range(5)]], 'sequence', 5)
    # nothing else: they are
    self.check([f'masks/{i}.png' for i in range(5)], 'sequence', 5)
    self.check([f'{i}_depth.png' for i in range(5)], 'sequence', 5)

  def test_cameras(self):
    folder = self.check([f'mav0/{cam}/data/{i:04d}.png' for cam in ('cam1', 'cam0') for i in range(10)] + ['mav0/imu0/data.csv', 'readme.txt'], 'cameras', 2, each=10)
    # the same moment for each, named as people name them
    self.assertEqual(folder.frames, [('mav0/cam0/data/0005.png', 'cam0'), ('mav0/cam1/data/0005.png', 'cam1')])
    self.assertEqual(folder.mosaic(), ['mav0/cam0/data/0005.png', 'mav0/cam1/data/0005.png'])
    self.check([f'image_0{cam}/data/{i:010d}.png' for cam in range(4) for i in range(5)], 'cameras', 4)
    self.check([f'{side}_{i:04d}.jpg' for side in ('left', 'right') for i in range(60)], 'cameras', 2, each=60)
    self.check(['front.jpg', 'front-left.jpg', 'front-right.jpg', 'rear.jpg'], 'cameras', 4)

  def test_views_and_folders(self):
    self.check([f'{d}/{i:04d}.png' for d in ('noisy', 'clean') for i in range(8)], 'views', 2)
    self.check([f'scene_{s}/{i}.png' for s in range(16) for i in range(3)], 'folders', 16, truncated=False)
    # a dataset: some of its folders are looked at, all are counted
    listing = tree(*[f'scene_{s}/{i}.png' for s in range(500) for i in range(3)])
    folder = describe(listing)
    self.assertEqual((folder.kind, folder.count, len(listing.asked)), ('folders', 500, 1 + rules.SAMPLED_FOLDERS))

  def test_a_cover_wins(self):
    folder = self.check([*frames(10), 'cover.jpg'], 'sequence', 10, cover='cover.jpg')
    self.assertEqual(rules.choose(folder, lambda path: path)[1], 'cover.jpg')
    self.assertEqual(self.check(['thumbnail.png', 'notes.txt'], 'files', 2, cover='thumbnail.png').candidates, [])
    self.assertEqual(self.check([*[f'cam{c}/{i}.png' for c in range(2) for i in range(3)], 'preview.png'], 'cameras', 2).mosaic(), [])

  def test_raw_videos_and_others(self):
    self.check([*[f'burst_{i:02d}.raw' for i in range(8)], 'chart.png'], 'sequence', 8, format='.raw')
    # raw frames with a picture of each: the pictures are easier to read
    self.check([f'{i}.{suffix}' for i in range(5) for suffix in ('raw', 'jpg', 'yaml')], 'sequence', 5, format='.jpg')
    self.check(['a.mp4', 'b.mp4', 'notes.txt'], 'videos', 2)
    # a format nobody knows: asked to the decoders
    self.check([f'{i}.hex' for i in range(5)], 'sequence', 5, unsure=True)
    self.check([f'{i}.json' for i in range(12)], 'files', 12, first=None)
    self.check([], 'empty', 0)
    self.assertEqual(describe(lambda path, limit: None).kind, 'unreadable')

  def test_bounded(self):
    asked = []

    def endless(path, limit):
      asked.append(limit)
      return Listing([f'{i}.png' for i in range(limit)] if path.count('/') == 1 else [], [f'd{i}' for i in range(50)], True)
    folder = describe(endless)
    self.assertTrue(folder.count)
    self.assertLessEqual(len(asked), rules.MAX_FOLDERS)
    self.assertLessEqual(sum(1 for limit in asked if limit == rules.MAX_ENTRIES) * rules.MAX_ENTRIES, 2 * rules.MAX_TOTAL)
    folder = describe(tree(*frames(rules.MAX_ENTRIES + 10)))
    self.assertEqual((folder.kind, folder.count, folder.truncated), ('sequence', rules.MAX_ENTRIES, True))

  def test_kept_as_json(self):
    import json
    folder = describe(tree(*[f'cam{c}/{i}.png' for c in range(2) for i in range(9)]))
    self.assertEqual(rules.Folder.from_dict(json.loads(json.dumps(folder.to_dict()))), folder)


def scene(shift=0, light=1.0):
  """A picture with things in it, that moves"""
  from PIL import Image, ImageDraw
  image = Image.new('RGB', (160, 90), tuple(int(c * light) for c in (90, 140, 220)))
  draw = ImageDraw.Draw(image)
  draw.rectangle((0, 50, 160, 90), fill=tuple(int(c * light) for c in (60, 60, 60)))
  draw.rectangle((20 + shift, 30, 60 + shift, 70), fill=tuple(int(c * light) for c in (240, 240, 230)))
  return image


def photo(seed):
  """A picture that looks like no other"""
  import random
  from PIL import Image
  noise = random.Random(seed)
  return Image.frombytes('L', (6, 4), bytes(noise.randrange(256) for _ in range(24))).resize((160, 90), Image.Resampling.BICUBIC)


class TestTheirPicture(unittest.TestCase):
  def choose(self, folder, images):
    read = []

    def reader(path):
      read.append(path)
      return images(path)
    chosen, cover = rules.choose(folder, reader)
    return chosen, cover, read

  def test_not_a_black_frame(self):
    folder = describe(tree(*[f'{i}.png' for i in range(1, 101)]))
    number = lambda path: int(path.split('.')[0])
    # recorded with the lens cap on until frame 60
    chosen, cover, read = self.choose(folder, lambda path: scene(number(path) // 4, light=0 if number(path) < 60 else 1))
    self.assertEqual((chosen.kind, cover), ('sequence', '75.png'))
    self.assertLessEqual(len(read), rules.TRIES + 3)
    # the usual: the middle one, and the next to see that they look alike
    self.assertEqual(self.choose(folder, lambda path: scene(number(path) // 4))[1:], ('51.png', ['51.png', '52.png']))
    # black everywhere: one of them all the same
    self.assertIsNotNone(self.choose(folder, lambda path: scene(light=0))[1])

  def test_numbered_photos_are_images(self):
    folder = describe(tree(*[f'{i:04d}.png' for i in range(30)]))
    self.assertEqual(folder.kind, 'sequence')
    chosen, cover, read = self.choose(folder, photo)
    self.assertEqual((chosen.kind, len(chosen.mosaic())), ('images', 4))
    self.assertLessEqual(len(read), 5)
    # not the same shape
    chosen, _, _ = self.choose(folder, lambda path: scene() if int(path[:4]) % 2 else scene().rotate(90, expand=True))
    self.assertEqual(chosen.kind, 'images')

  def test_cameras_at_a_moment_when_there_is_something(self):
    folder = describe(tree(*[f'cam{c}/{i:02d}.png' for c in range(2) for i in range(20)]))
    chosen, cover, _ = self.choose(folder, lambda path: scene(light=0 if int(path[5:7]) == 10 else 1))
    self.assertEqual(cover, 'cam0/05.png')
    self.assertEqual(chosen.mosaic(), ['cam0/05.png', 'cam1/05.png'])

  def test_formats_nothing_reads(self):
    folder = describe(tree(*[f'{i}.raw' for i in range(9)], 'chart.png'))
    chosen, cover, read = self.choose(folder, lambda path: scene() if path.endswith('.png') else None)
    self.assertEqual((chosen.kind, chosen.count, cover, len(read)), ('sequence', 9, 'chart.png', 3))
    chosen, cover, read = self.choose(describe(tree(*[f'{i}.hex' for i in range(9)])), lambda path: None)
    self.assertEqual((chosen.kind, chosen.count, cover, len(read)), ('files', 9, None, 2))

  def test_mosaics(self):
    for n in range(2, 8):
      self.assertEqual(rules.mosaic([scene()] * n, 512, 384).size, (512, 384))
    # wide images are stacked, tall ones side by side
    wide, tall = scene().resize((300, 90)), scene().resize((90, 160))
    self.assertEqual(rules.mosaic([wide, wide], 512, 384).getpixel((256, 192)), (28, 33, 39))
    self.assertEqual(rules.mosaic([tall, tall], 512, 384).getpixel((256, 100)), (28, 33, 39))


class TestFoldersOnDisk(unittest.TestCase):
  def test_listing(self):
    with tempfile.TemporaryDirectory() as tmp:
      root = Path(tmp) / 'input'
      (root / 'cam0').mkdir(parents=True)
      (Path(tmp) / 'elsewhere').mkdir()
      for name in ('a.png', '.hidden.png', 'notes', 'cam0/1.png'):
        (root / name).write_text('')
      os.symlink(Path(tmp) / 'elsewhere', root / 'linked')
      os.symlink(Path(tmp) / 'gone.png', root / 'broken.png')
      listing = rules.list_folder(root)
      files, folders, truncated = listing('', 100)
      self.assertEqual((sorted(files), sorted(folders), truncated), (['a.png', 'broken.png', 'notes'], ['cam0', 'linked'], False))
      self.assertEqual(rules.list_folder(root, allowed=lambda path: False)('', 100).folders, ['cam0'])
      self.assertEqual(listing('cam0', 100).files, ['1.png'])
      self.assertTrue(listing('', 2).truncated)
      self.assertIsNone(listing('missing', 100))


if __name__ == '__main__':
  unittest.main()
