// What shows an input's image in the viewer (InputPicture.jsx), the best first. The viewer opens one, and the next one when
// it fails:
// 1. the image server's tiles, like runs' images: for big files the server says it shows like browsers do (`tiles` of
//    GET /inputs/<id>: annotations are in the pixels as browsers show them, EXIF orientation applied). The viewer itself
//    falls back to the file when the image server doesn't serve it (run_image_urls)
// 2. the file under /s/ (`file_url`), sent by nginx
// 3. the file from the API: for a proxy that doesn't have it under /s/
// 4. the server's preview, a JPEG of 1024 pixels at most: for formats browsers don't decode
import { input_file_url, input_name, is_browser_image, thumbnail_url } from "./api";
import { run_image_urls } from "../viewers/images/utils";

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

// `data`: the answer of GET /inputs/<id>, undefined when it failed
// => [{image, preview}], `image` for the viewer; `preview`: it's the server's preview, its `url` comes with the attempts to get it
export const input_pictures = ({ project, input, data, image_servers }) => {
  const label = input_name(input);
  const api = input_file_url(project, input);
  const preview = { preview: true, image: { url: thumbnail_url(project, input, 1024), label, href: api } };
  if (!is_browser_image(input.path)) return [preview];
  const url = data?.file_url;
  return [
    ...(url ? [{ preview: false, image: { ...(data.tiles && is_big(data) ? image_urls(url, image_servers) : { url }), label, href: url } }] : []),
    { preview: false, image: { url: api, label, href: api } },
    preview,
  ];
};
