"""
recording.mcap: what the robot saw and where it thought it was, over time, for QA-Board's recording viewer (the Rerun
viewer, in the web app) and for Foxglove. MCAP with Foxglove's message schemas:
- /tf: map -> base_link, the estimated pose at each frame, and base_link -> camera, where the camera is mounted,
- /camera/depth/image and /camera/depth/camera_info: the noisy depth images (16-bit millimeters, as ROS' 16UC1) and the
  camera's intrinsics: viewers draw the depth in 3D, where the estimate puts the camera,
- /odometry/path and /groundtruth/path: the estimated path so far, and the true path, as points,
- /map/points and /groundtruth/map: the keyframes' points where the final trajectory puts them, as the robot adds
  them, and where they really are.
Paths are point clouds: Foxglove's PosesInFrame has no drawing in Rerun, both draw point clouds.
Times start at 0 at the first frame: two runs of a sequence have the same times, and the viewer plays them in sync.
"""
import numpy as np
from scipy.spatial.transform import Rotation

import foxglove
from foxglove.channels import CameraCalibrationChannel, FrameTransformsChannel, PointCloudChannel, RawImageChannel
from foxglove.messages import (CameraCalibration, FrameTransform, FrameTransforms, PackedElementField,
                               PackedElementFieldNumericType, PointCloud, Pose, Quaternion, RawImage, Timestamp,
                               Vector3)

import sensors

F32, U8 = PackedElementFieldNumericType.Float32, PackedElementFieldNumericType.Uint8
FIELDS = [PackedElementField(name=n, offset=4 * i, type=F32) for i, n in enumerate('xyz')] + \
         [PackedElementField(name=n, offset=12 + i, type=U8) for i, n in enumerate(['red', 'green', 'blue', 'alpha'])]
IDENTITY = Pose(position=Vector3(x=0, y=0, z=0), orientation=Quaternion(x=0, y=0, z=0, w=1))
PATH_STEP = 0.04        # m between the paths' points
PATH_EVERY = 0.5        # s between the updates of the estimated path
MAP_EVERY = 2.0         # s between the updates of the map: each update has all its points
MAP_VOXEL = 0.15        # m, the map's resolution in the recording (map.pcd's is finer)
DEPTH_EVERY = 2         # a depth image every 2 frames: they're most of the file


def _stamp(ns):
    return Timestamp(sec=int(ns // 1_000_000_000), nsec=int(ns % 1_000_000_000))


def _quaternion(R):
    x, y, z, w = Rotation.from_matrix(R).as_quat()
    return Quaternion(x=float(x), y=float(y), z=float(z), w=float(w))


def _cloud(ns, points, rgb):
    data = np.zeros(len(points), dtype=[('xyz', '<f4', 3), ('rgba', 'u1', 4)])
    data['xyz'] = points
    data['rgba'][:, :3] = rgb
    data['rgba'][:, 3] = 255
    return PointCloud(timestamp=_stamp(ns), frame_id='map', pose=IDENTITY, point_stride=16, fields=FIELDS,
                      data=data.tobytes())


def _dense_path(positions, z=0.03):
    """Positions (n, 3) -> points PATH_STEP apart along the path, on the floor"""
    points = [positions[0]]
    for a, b in zip(positions[:-1], positions[1:]):
        steps = int(np.linalg.norm(b[:2] - a[:2]) / PATH_STEP)
        points.extend(a + (b - a) * (i + 1) / (steps + 1) for i in range(steps))
        points.append(b)
    points = np.array(points, dtype=np.float32)
    points[:, 2] = z
    return points


def _voxelized(points):
    keys = np.floor(points / MAP_VOXEL).astype(np.int64)
    _, first = np.unique(keys, axis=0, return_index=True)
    return points[np.sort(first)]


def _height_colors(points, low, high):
    """Orange shades by height, like the run's other outputs (outputs.NEW), lighter up high"""
    h = np.clip((points[:, 2] - low) / (high - low), 0, 1)[:, None]
    dark, light = np.array([150, 75, 20]), np.array([250, 190, 120])
    return (dark + (light - dark) * h).astype(np.uint8)


def write(path, depth, estimate, truth_poses, keyframes, map_points, colors):
    """
    depth: the depth images (meters, 0 = no data), estimate and truth_poses: (n, 4, 4) world <- body at each frame,
    keyframes: the odometry's keyframes (frame, final pose, points), map_points(keyframes, poses) -> the map's points,
    colors: {'new': rgb, 'truth': rgb}
    """
    frame_ns = [int(round(k * 1e9 / sensors.FPS)) for k in range(len(depth))]
    every = max(1, int(round(PATH_EVERY * sensors.FPS)))
    map_every = max(1, int(round(MAP_EVERY * sensors.FPS)))
    floor = float(np.min(truth_poses[:, 2, 3])) - sensors.CAMERA_HEIGHT
    estimated_path = _dense_path(estimate[:, :3, 3], z=floor + 0.03)
    # the frame that reaches each point of the dense path, by the distance traveled
    traveled = lambda xy: np.cumsum(np.r_[0, np.linalg.norm(np.diff(xy, axis=0), axis=1)])
    reached = np.searchsorted(traveled(estimate[:, :2, 3]), traveled(estimated_path[:, :2]))
    with foxglove.open_mcap(path, allow_overwrite=True):
        tf = FrameTransformsChannel('/tf')
        image = RawImageChannel('/camera/depth/image')
        info = CameraCalibrationChannel('/camera/depth/camera_info')
        path_estimate = PointCloudChannel('/odometry/path')
        path_truth = PointCloudChannel('/groundtruth/path')
        map_estimate = PointCloudChannel('/map/points')
        map_truth = PointCloudChannel('/groundtruth/map')

        # where things really are, from the start
        true_map = _voxelized(map_points(keyframes, [truth_poses[kf.frame] for kf in keyframes]))
        path_truth.log(_cloud(0, _dense_path(truth_poses[:, :3, 3], z=floor + 0.02), colors['truth']), log_time=0)
        map_truth.log(_cloud(0, true_map, colors['truth']), log_time=0)
        K = [sensors.FX, 0, sensors.CX, 0, sensors.FY, sensors.CY, 0, 0, 1]
        for k, ns in enumerate(frame_ns):
            P = estimate[k]
            tf.log(FrameTransforms(transforms=[
                FrameTransform(timestamp=_stamp(ns), parent_frame_id='map', child_frame_id='base_link',
                               translation=Vector3(x=float(P[0, 3]), y=float(P[1, 3]), z=float(P[2, 3])),
                               rotation=_quaternion(P[:3, :3])),
                # the body frame is centered on the camera (sensors.py): only the axes differ
                FrameTransform(timestamp=_stamp(ns), parent_frame_id='base_link', child_frame_id='camera',
                               translation=Vector3(x=0, y=0, z=0), rotation=_quaternion(sensors.R_BODY_CAMERA)),
            ]), log_time=ns)
            if k % DEPTH_EVERY == 0:
                mm = np.clip(np.round(depth[k] * 1000), 0, 65535).astype('<u2')
                info.log(CameraCalibration(timestamp=_stamp(ns), frame_id='camera', width=sensors.WIDTH,
                                           height=sensors.HEIGHT, K=K), log_time=ns)
                image.log(RawImage(timestamp=_stamp(ns), frame_id='camera', width=sensors.WIDTH, height=sensors.HEIGHT,
                                   encoding='16UC1', step=2 * sensors.WIDTH, data=mm.tobytes()), log_time=ns)
            last = k == len(frame_ns) - 1
            if k % every == 0 or last:
                path_estimate.log(_cloud(ns, estimated_path[reached <= k], colors['new']), log_time=ns)
            added = [kf for kf in keyframes if kf.frame <= k]
            if added and (k % map_every == 0 or last):
                points = _voxelized(map_points(added, [kf.pose for kf in added]))
                map_estimate.log(_cloud(ns, points, _height_colors(points, floor, floor + 2.6)), log_time=ns)

