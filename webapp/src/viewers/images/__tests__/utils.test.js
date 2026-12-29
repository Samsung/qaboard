import { describe, it, expect } from 'vitest';
import { iiif_url, getIiifEndpoint, is_image, run_image_urls } from '../utils';

describe('run_image_urls', () => {
  const run = '/s/mnt/qaboard/project/run';

  it('asks the image server for the TIFF next to a PNG, and falls back to the PNG, which browsers decode', () => {
    const urls = run_image_urls(run, 'out.png', { 'out.png': {}, 'out.tiff': {} });
    expect(urls.iiif).toBe('/iiif/2/mnt%2Fqaboard%2Fproject%2Frun%2Fout.tiff');
    expect(urls.url).toBe(`${run}/out.png`);
    // the link and the pixel values: the file the image server reads
    expect(urls.href).toBe(`${run}/out.tiff`);
    expect(urls.file).toBe(`${run}/out.tiff`);
  });

  it('falls back to the image itself without a TIFF', () => {
    const urls = run_image_urls(run, 'dir/a b.png', { 'dir/a b.png': {} });
    expect(urls.iiif).toBe('/iiif/2/mnt%2Fqaboard%2Fproject%2Frun%2Fdir%2Fa%20b.png');
    expect(urls.url).toBe(`${run}/dir/a%20b.png`);
  });

  it("says images a site's own image server renders don't get levels from their values", () => {
    const servers = { default: '/iiif/2/', 'raw,hex': '/iiif/cde/' };
    expect(run_image_urls(run, 'frame.raw', { 'frame.raw': {} }, servers).levelsFromValues).toBe(false);
    expect(run_image_urls(run, 'out.png', { 'out.png': {}, 'out.tiff': {} }, servers).levelsFromValues).toBe(true);
    expect(run_image_urls(run, 'frame.raw').levelsFromValues).toBe(true);
  });

  it('has no fallback for what browsers can\'t decode', () => {
    expect(run_image_urls(run, 'frame.tiff', { 'frame.tiff': {} }).url).toBeUndefined();
    expect(run_image_urls(run, 'frame.raw').url).toBeUndefined();
  });
});

describe('names that mean something in URLs', () => {
  it('are kept, and asked for as they are', () => {
    const name = 'a b/100% #1 %20 é?.png';
    const { iiif, url, href, file } = run_image_urls('/s/data/50%25', name);
    for (const each of [url, href, file]) {
      expect(each).not.toMatch(/[#? ]/);
      expect(decodeURIComponent(each)).toBe(`/s/data/50%/${name}`);
    }
    expect(iiif).not.toMatch(/[#? ]/);
    expect(decodeURIComponent(iiif)).toBe(`/iiif/2/data/50%/${name}`);
  });
});

it('knows images by their extension', () => {
  for (const path of ['a.png', 'a.jpg', 'a.bmp', 'a.avif', 'a.tiff'])
    expect([path, is_image({ path })]).toEqual([path, true]);
  for (const path of ['a.txt', 'a.mp4', undefined])
    expect([path, !!is_image({ path })]).toEqual([path, false]);
});

describe('iiif_url', () => {
  it('uses Cantaloupe\'s IIIF Image API 2 endpoint by default', () => {
    expect(iiif_url('/s/mnt/qaboard/project/run', 'output.png'))
      .toBe('/iiif/2/mnt%2Fqaboard%2Fproject%2Frun%2Foutput.png');
  });

  it('picks the image server configured for the extension', () => {
    const servers = { default: '/iiif/2/', 'raw,hex': 'https://iip.example.com/fcgi-bin/iipsrv.fcgi?IIIF=/' };
    expect(getIiifEndpoint('frame.raw', servers)).toBe('https://iip.example.com/fcgi-bin/iipsrv.fcgi?IIIF=/');
    expect(getIiifEndpoint('frame.png', servers)).toBe('/iiif/2/');
  });
});
