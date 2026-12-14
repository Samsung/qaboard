// Reads point clouds: PCD, PLY and LAS files, told apart by their first bytes. Returns a cloud (see cloud.js).
import { as_bytes } from './cloud';
import { is_las, parseLas } from './las';
import { parsePcd } from './pcd';
import { parsePly } from './ply';

export const cloud_format = data => {
  const bytes = as_bytes(data);
  if (is_las(bytes)) return 'las';
  if (bytes[0] === 0x70 && bytes[1] === 0x6c && bytes[2] === 0x79 && (bytes[3] === 10 || bytes[3] === 13)) return 'ply';  // ply\n
  return 'pcd';
};

export const parseCloud = (data, options) => {
  const bytes = as_bytes(data);
  const format = cloud_format(bytes);
  if (format === 'las') return parseLas(bytes, options);
  if (format === 'ply') return parsePly(bytes, options);
  return parsePcd(bytes, options);
};
