// What shows an input's image in the viewer (InputPicture.jsx), the best first. The viewer opens one, and the next one when
// it fails:
// 1. the image server that reads its format, at its full size, like runs' images (image_server_url): the site's own for the
//    formats it's configured for, e.g. raws (QABOARD_IMAGE_SERVERS), QA-Board's for TIFFs
// For what browsers decode:
// 2. the image server's tiles, for big files the server says it shows like browsers do (`tiles` of GET /inputs/<id>:
//    annotations are in the pixels as browsers show them, EXIF orientation applied). The viewer itself falls back to the
//    file when the image server doesn't serve it (run_image_urls)
// 3. the file under /s/ (`file_url`), sent by nginx
// 4. the file from the API: for a proxy that doesn't have it under /s/
// And last, never without saying it (PreviewTag.jsx):
// 5. the server's preview, a JPEG of 1024 pixels at most
import { input_file_url, input_name, is_browser_image, thumbnail_url } from "./api";
import { ownIiifEndpoint, run_image_urls } from "../viewers/images/utils";

// Smaller images are sooner there whole than in tiles: a dozen requests, and PNG tiles are bigger than a small JPEG
const min_tiles_bytes = 2 * 1024 ** 2;
const min_tiles_pixels = 8e6;
const is_big = ({ size, image_width, image_height }) => size > min_tiles_bytes || image_width * image_height > min_tiles_pixels;

// {iiif, url} of a file under /s/, by its URL
const image_urls = (file_url, image_servers) => {
  const slash = file_url.lastIndexOf('/');
  const { iiif, url } = run_image_urls(file_url.slice(0, slash), decodeURIComponent(file_url.slice(slash + 1)), null, image_servers);
  return { iiif, url };
};

const is_tiff = path => /\.tiff?$/i.test(path ?? '');

// Whether an image server may show the format, before the server says where the file is
export const may_be_served = (path, image_servers) => !!ownIiifEndpoint(path, image_servers) || is_tiff(path);

// The image server's address of a file (`path`, its URL `file_url`), of an input or in a folder input, null when none shows it.
// `data`: the answer of GET /inputs/<id>. TIFFs: only those it shows right (`tiles`)
export const image_server_url = ({ path, file_url, data, image_servers }) => {
  // in a bucket of inputs: image servers don't read those
  if (!file_url || data?.storage === 'bucket') return null;
  return ownIiifEndpoint(path, image_servers) || (is_tiff(path) && data?.tiles) ? image_urls(file_url, image_servers).iiif : null;
};

// `data`: the answer of GET /inputs/<id>, undefined when it failed
// => [{image, preview, rendered}], `image` for the viewer; `preview`: it's the server's preview, its `url` comes with the attempts
// to get it; `rendered`: an image server made it from a format whose pixels only it knows, maybe at another size
export const input_pictures = ({ project, input, data, image_servers }) => {
  const label = input_name(input);
  const api = input_file_url(project, input);
  const preview = { preview: true, image: { url: thumbnail_url(project, input, 1024), label, href: api } };
  const url = data?.file_url;
  const iiif = image_server_url({ path: input.path, file_url: url, data, image_servers });
  const rendered = iiif ? [{ preview: false, rendered: true, image: { iiif, label, href: url } }] : [];
  if (!is_browser_image(input.path)) return [...rendered, preview];
  return [
    ...rendered,
    ...(url ? [{ preview: false, image: { ...(!iiif && data.tiles && is_big(data) ? image_urls(url, image_servers) : { url }), label, href: url } }] : []),
    { preview: false, image: { url: api, label, href: api } },
    preview,
  ];
};
