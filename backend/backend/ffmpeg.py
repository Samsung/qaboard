"""
Opening the videos runs saved with FFmpeg (PyAV). Users write those files: whatever their names, FFmpeg reads what
their content says they are, and some formats are lists of other files to read (HLS and DASH playlists, concat
scripts...), anywhere on the server. Who asks for a video may read that file, not those it names.

So we only read files, in formats that hold their own frames. Everything that opens users' files with FFmpeg goes
through `open_media` (tests/test_video.py checks it).
"""

# FFmpeg's demuxers that only read the file they're given. Not: hls, dash, concat, sdp, rtsp, image2 (sequences), imf...
VIDEO_FORMATS = (
  'mov', 'mp4', 'm4a', '3gp', '3g2', 'mj2', 'matroska', 'webm', 'avi', 'mpeg', 'mpegts', 'mpegvideo', 'asf', 'flv',
  'ogg', 'mxf', 'nut', 'ivf', 'obu', 'h264', 'hevc', 'm4v', 'yuv4mpegpipe', 'gif', 'apng', 'dv',
)
# one image, read as a stream
IMAGE_FORMATS = ('png_pipe',)


def open_media(path, formats=VIDEO_FORMATS):
  """av.open for a file users wrote: raises av.error.FFmpegError (a ValueError or an OSError) for the other formats"""
  import av
  return av.open(str(path), options={'protocol_whitelist': 'file', 'format_whitelist': ','.join(formats)})
