// The image that stands for a run in Tiles and Rows
import { cover_of, cover_urls, file_in, max_full_size } from '../cover';

const output = { id: 1, output_dir_url: '/s/out/1', data: {} };
const config = visualizations => ({ outputs: { visualizations } });
const file = { md5: 'a', st_size: 10 };
const path_of = (visualizations, manifest, controls) => cover_of({ output, manifest, config: config(visualizations), controls }).path;

const report = { name: 'Report', path: 'report.txt' };
const noise = { name: 'Noise', path: 'noise.png', default_hidden: true };
const photo = { name: 'Photo', path: 'photo.png' };
const manifest = { 'report.txt': file, 'noise.png': file, 'photo.png': file };

test('it is the first image shown, that the run has', () => {
  expect(path_of([report, noise, photo], manifest)).toBe('photo.png');
  expect(path_of([noise, photo], manifest, { show: { Noise: true } })).toBe('noise.png');
  expect(path_of([{ name: 'Missing', path: 'missing.png' }, photo], manifest)).toBe('photo.png');
  expect(path_of([report], { 'report.txt': file })).toBeNull();
});

test('it follows the options chosen for the page', () => {
  const frames = [{ name: 'Frames', path: 'frame_:frame.png' }];
  const files = { 'frame_1.png': file, 'frame_2.png': file };
  expect(path_of(frames, files, { dynamic_options: { frame: ['1'] } })).toBe('frame_1.png');
  expect(path_of(frames, files, { dynamic_options: { frame: ['2'] } })).toBe('frame_2.png');
});

test('runs that saved another format are found, like in the cards', () => {
  expect(file_in({ 'a.tiff': file }, 'a.png')).toBe('a.tiff');
  expect(file_in({ 'a.bmp': file }, 'a.png')).toBeNull();
  expect(file_in({ 'a.bmp': file }, 'a.png', 'reference')).toBe('a.bmp');
  expect(file_in(undefined, 'a.png')).toBeNull();
});

test('the image server makes it small; else the file itself, unless it is large', () => {
  const urls = size => cover_urls(output, 'photo.png', { 'photo.png': { md5: 'a', st_size: size } }, undefined, 360);
  expect(urls(10)).toHaveLength(2);
  expect(urls(10)[0]).toMatch(/\/full\/!360,360\/0\/default\.jpg$/);
  expect(urls(max_full_size + 1)).toHaveLength(1);
});
