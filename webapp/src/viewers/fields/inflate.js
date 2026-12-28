// The decompressed bytes. format: 'gzip', 'deflate-raw' (zips)...
export const inflate = async (bytes, format) => {
  if (typeof DecompressionStream === 'undefined') throw new Error("This browser can't decompress files: update it, or save the file without compression");
  const stream = new DecompressionStream(format);
  const writer = stream.writable.getWriter();
  // errors show when we read
  writer.write(bytes).then(() => writer.close()).catch(() => {});
  try {
    return new Uint8Array(await new Response(stream.readable).arrayBuffer());
  } catch (error) {
    throw new Error(`Could not decompress the file: ${error?.message ?? error}`, { cause: error });
  }
};
