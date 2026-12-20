"""
Writes the point clouds in tests/fixtures/pointclouds/, as Open3D, pypcd4 (like PCL), plyfile and laspy write them,
and expected.json: their points, which the web app's point cloud viewer must read (webapp/src/viewers/pointcloud/).
Run it again after changing it:
    uv run --no-project --python 3.12 --with open3d==0.20.0 --with pypcd4==1.5.1 --with plyfile==1.1.2 --with laspy==2.7.0 \
      python tests/fixtures/pointclouds/make.py
(Open3D needs libEGL and libGL: apt-get install libegl1 libgl1 libgomp1)
"""
import json
from pathlib import Path

import laspy
import numpy as np
import open3d as o3d
import plyfile
from pypcd4 import Encoding, PointCloud as PypcdCloud

here = Path(__file__).resolve().parent
n = 60
i = np.arange(n)
# on a grid, so that LZF finds repeated bytes and writes back references
xyz = np.stack([(i % 5) * 0.5, (i // 5 % 4) * 0.25, (i // 20) * 0.1 + 0.01 * i], axis=1).astype(np.float32)
rgb = np.stack([i * 4, 255 - i * 4, np.full(n, 128)], axis=1).astype(np.uint8)
intensity = (i / n).astype(np.float32)
label = (i % 3).astype(np.uint32)
normals = np.tile(np.array([0, 0, 1], dtype=np.float32), (n, 1))

# Open3D: xyz, colors, normals, in PCD (ascii, binary, binary_compressed) and PLY (ascii, binary)
cloud = o3d.geometry.PointCloud(o3d.utility.Vector3dVector(xyz.astype(np.float64)))
cloud.colors = o3d.utility.Vector3dVector(rgb / 255.0)
cloud.normals = o3d.utility.Vector3dVector(normals.astype(np.float64))
o3d.io.write_point_cloud(str(here / 'open3d.ascii.pcd'), cloud, write_ascii=True)
o3d.io.write_point_cloud(str(here / 'open3d.binary.pcd'), cloud)
o3d.io.write_point_cloud(str(here / 'open3d.binary_compressed.pcd'), cloud, compressed=True)
o3d.io.write_point_cloud(str(here / 'open3d.ascii.ply'), cloud, write_ascii=True)
o3d.io.write_point_cloud(str(here / 'open3d.binary.ply'), cloud)

# Like PCL: x y z intensity label and a packed rgb (a float whose bits are 0x00RRGGBB), binary_compressed
packed = PypcdCloud.encode_rgb(rgb)
pcl = PypcdCloud.from_points(
    [xyz[:, 0], xyz[:, 1], xyz[:, 2], intensity, label, packed],
    ('x', 'y', 'z', 'intensity', 'label', 'rgb'),
    (np.float32, np.float32, np.float32, np.float32, np.uint32, np.float32),
)
pcl.save(str(here / 'pcl.binary_compressed.pcd'), encoding=Encoding.BINARY_COMPRESSED)

# An organized cloud (10 x 6), like a depth camera's: missing points are NaN
organized = xyz.copy()
organized[::7] = np.nan
pcl = PypcdCloud.from_points([organized[:, 0], organized[:, 1], organized[:, 2]], ('x', 'y', 'z'), (np.float32,) * 3)
pcl.metadata.width, pcl.metadata.height = 10, 6
pcl.save(str(here / 'organized.binary.pcd'), encoding=Encoding.BINARY)

# PLY big endian, with intensity, a label, and faces after the vertices (a mesh)
vertices = np.array(
    [(*p, v, int(c)) for p, v, c in zip(xyz.tolist(), intensity.tolist(), label.tolist())],
    dtype=[('x', 'f4'), ('y', 'f4'), ('z', 'f4'), ('scalar_intensity', 'f4'), ('label', 'u1')],
)
faces = np.array([([0, 1, 2],), ([1, 2, 3],)], dtype=[('vertex_indices', 'i4', (3,))])
plyfile.PlyData(
    [plyfile.PlyElement.describe(vertices, 'vertex'), plyfile.PlyElement.describe(faces, 'face')],
    byte_order='>',
).write(str(here / 'plyfile.binary_big_endian.ply'))

# LAS 1.2, point format 3 (colors in 16 bits), and LAS 1.4, point format 6, at UTM-like coordinates
utm = np.array([500000.0, 4100000.0, 120.0])
for name, version, point_format, origin in [('laspy.las12.las', '1.2', 3, np.zeros(3)), ('laspy.las14.las', '1.4', 6, utm)]:
    header = laspy.LasHeader(version=version, point_format=point_format)
    header.scales = np.array([0.001, 0.001, 0.001])
    header.offsets = origin
    las = laspy.LasData(header)
    las.x, las.y, las.z = (xyz[:, a].astype(np.float64) + origin[a] for a in range(3))
    las.intensity = (intensity * 1000).astype(np.uint16)
    las.classification = label.astype(np.uint8) + 1
    if point_format == 3:
        las.red, las.green, las.blue = (rgb[:, c].astype(np.uint16) * 257 for c in range(3))
    las.write(str(here / name))

expected = {
    'xyz': np.round(xyz.astype(np.float64), 6).tolist(),
    'rgb': rgb.tolist(),
    'intensity': np.round(intensity.astype(np.float64), 6).tolist(),
    'label': label.tolist(),
    'nan_rows': list(range(0, n, 7)),
    'utm': utm.tolist(),
}
(here / 'expected.json').write_text(json.dumps(expected) + '\n')
