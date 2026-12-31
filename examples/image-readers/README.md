# Read your image formats: two examples

[Image readers](https://samsung.github.io/qaboard/docs/backend-admin/thumbnails#image-reader) for two formats often used
for sensors' images, written so that the server never has a 200-megapixel image in memory. They aren't a package: copy
the one you need in yours, change what its header says of your format, and declare it in `pyproject.toml`.

- [`raws.py`](raws.py): values as they are in memory, in a `.raw`, and a JSON file next to it with their size and type. It
  returns a memory map: the image viewer reads the regions it shows from the file, and nothing is copied.
- [`hex_texts.py`](hex_texts.py): a `.hex` text with a line per pixel, and a footer with the size and type. Lines have any
  length, so there's no way to find a pixel without reading what's before. It gives the image by bands of rows, that the
  server writes in its cache as they come.

They're tested in `backend/tests/test_example_readers.py`.
