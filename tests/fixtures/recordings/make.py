# /// script
# requires-python = ">=3.11"
# dependencies = ["foxglove-sdk==0.32.2", "numpy"]
# ///
"""
Small robotics recordings for the web app's recording viewer (webapp/src/viewers/rerun/): its playground and its
end-to-end test. Two runs of a robot driving a loop around shelves: in the new one, its odometry drifts.
Each MCAP has Foxglove's schemas: transforms (/tf), the estimated and true paths, the map's points, a depth camera.
The paths are point clouds: Rerun shows Foxglove's PosesInFrame as poses without drawing them.

    uv run tests/fixtures/recordings/make.py   # writes new.mcap and reference.mcap next to this file
"""
import math
from pathlib import Path

import numpy as np
import foxglove
from foxglove.channels import (CameraCalibrationChannel, FrameTransformsChannel, PointCloudChannel, RawImageChannel)
from foxglove.messages import (CameraCalibration, FrameTransform, FrameTransforms, PackedElementField,
                               PackedElementFieldNumericType, PointCloud, Pose, Quaternion, RawImage,
                               Timestamp, Vector3)

HERE = Path(__file__).parent
FPS = 10
SECONDS = 12
F32, U8 = PackedElementFieldNumericType.Float32, PackedElementFieldNumericType.Uint8
FIELDS = [PackedElementField(name=n, offset=4 * i, type=F32) for i, n in enumerate('xyz')] + \
         [PackedElementField(name=n, offset=12 + i, type=U8) for i, n in enumerate(['red', 'green', 'blue', 'alpha'])]


def quat_z(yaw):
    return Quaternion(x=0, y=0, z=math.sin(yaw / 2), w=math.cos(yaw / 2))


def stamp(t):
    return Timestamp(sec=int(t), nsec=int(round((t % 1) * 1e9)))


def shelves(rng):
    """Points on the faces of 4 shelves around the loop"""
    points = []
    for cx, cy in [(-3, -2), (3, -2), (-3, 2), (3, 2)]:
        n = 1500
        extent = np.array([1.5, 0.4, 1.0])
        u = rng.uniform(-1, 1, (n, 3)) * extent
        face = rng.integers(0, 3, n)
        rows = np.arange(n)
        u[rows, face] = np.sign(u[rows, face]) * extent[face]
        points.append(u + [cx, cy, 1.0])
    return np.concatenate(points).astype(np.float32)


def packed(points, rgb):
    data = np.zeros(len(points), dtype=[('xyz', '<f4', 3), ('rgba', 'u1', 4)])
    data['xyz'] = points
    data['rgba'][:, :3] = rgb
    data['rgba'][:, 3] = 255
    return data.tobytes()


ORANGE, GREEN = (217, 130, 43), (35, 133, 81)


def path_cloud(t, poses, rgb):
    """The path so far, (x, y) positions, as points 2 cm apart"""
    xyz = np.array([[x, y, 0.05] for x, y in poses], dtype=np.float32)
    if len(xyz) > 1:
        steps = [np.linspace(a, b, max(2, int(np.linalg.norm(b - a) / 0.02)), endpoint=False) for a, b in zip(xyz[:-1], xyz[1:])]
        xyz = np.concatenate(steps + [xyz[-1:]]).astype(np.float32)
    return PointCloud(timestamp=stamp(t), frame_id='map', pose=Pose(position=Vector3(x=0, y=0, z=0), orientation=quat_z(0)),
                      point_stride=16, fields=FIELDS, data=packed(xyz, np.array(rgb, dtype=np.uint8)))


def write(path, drift):
    rng = np.random.default_rng(0)
    world = shelves(rng)
    true_poses, estimated = [], []
    with foxglove.open_mcap(path, allow_overwrite=True):
        tf = FrameTransformsChannel('/tf')
        # Paths as points: Rerun draws Foxglove's PosesInFrame as nothing, both draw point clouds
        estimate_ch = PointCloudChannel('/odometry/path')
        truth_ch = PointCloudChannel('/groundtruth/path')
        cloud_ch = PointCloudChannel('/map/points')
        depth_ch = RawImageChannel('/camera/depth/image')
        calib_ch = CameraCalibrationChannel('/camera/depth/camera_info')
        for k in range(FPS * SECONDS):
            t = k / FPS
            ns = int(round(t * 1e9))
            a = 2 * math.pi * t / SECONDS
            x, y, yaw = 5 * math.cos(a), 3.6 * math.sin(a), a + math.pi / 2
            ex, ey, eyaw = x + drift * t * 0.08, y + drift * (t ** 1.5) * 0.03, yaw + drift * t * 0.01
            true_poses.append((x, y))
            estimated.append((ex, ey))
            tf.log(FrameTransforms(transforms=[
                FrameTransform(timestamp=stamp(t), parent_frame_id='map', child_frame_id='base_link',
                               translation=Vector3(x=ex, y=ey, z=0), rotation=quat_z(eyaw)),
                FrameTransform(timestamp=stamp(t), parent_frame_id='base_link', child_frame_id='camera',
                               translation=Vector3(x=0.2, y=0, z=0.8),
                               # optical frame: z forward, x right, y down
                               rotation=Quaternion(x=-0.5, y=0.5, z=-0.5, w=0.5)),
            ]), log_time=ns)
            estimate_ch.log(path_cloud(t, estimated, ORANGE), log_time=ns)
            truth_ch.log(path_cloud(t, true_poses, GREEN), log_time=ns)
            if k % 5 == 0:
                # the map: the shelves' points seen so far, where the estimate puts them
                offset = np.array([ex - x, ey - y, 0], dtype=np.float32)
                seen = world[np.linalg.norm(world[:, :2] - [x, y], axis=1) < 6]
                height = np.clip(seen[:, 2] / 2, 0, 1)
                rgb = np.stack([60 + 180 * height, 120 + 60 * (1 - height), 220 - 160 * height], axis=1).astype(np.uint8)
                cloud_ch.log(PointCloud(timestamp=stamp(t), frame_id='map', pose=Pose(position=Vector3(x=0, y=0, z=0), orientation=quat_z(0)),
                                        point_stride=16, fields=FIELDS, data=packed(seen + offset, rgb)), log_time=ns)
            w, h = 64, 48
            calib_ch.log(CameraCalibration(timestamp=stamp(t), frame_id='camera', width=w, height=h,
                                           K=[40, 0, w / 2, 0, 40, h / 2, 0, 0, 1]), log_time=ns)
            depth = (np.linspace(0, 1, w)[None, :] * np.linspace(0.3, 1, h)[:, None] + 0.2 * math.sin(a * 3)) % 1
            depth_ch.log(RawImage(timestamp=stamp(t), frame_id='camera', width=w, height=h, encoding='mono8', step=w,
                                  data=(depth * 255).astype(np.uint8).tobytes()), log_time=ns)


if __name__ == '__main__':
    write(HERE / 'reference.mcap', drift=0.0)
    write(HERE / 'new.mcap', drift=1.0)
    for name in ['reference.mcap', 'new.mcap']:
        print(name, (HERE / name).stat().st_size, 'bytes')
