// @ts-check
// Whether two runs made the same file, from what their manifests say
/** @import { ManifestFile } from "../api/types" */

const checked_cde_attrs = ["width", "height", "format", "imageType", "md5_data"]
/** @type {(meta_1: ManifestFile, meta_2: ManifestFile) => boolean} */
const same_attrs = (meta_1, meta_2) => checked_cde_attrs
  .filter(attr => meta_1[attr] !== undefined && meta_2[attr] !== undefined)
  .every(attr => meta_1[attr] === meta_2[attr]);

// How two runs' files compare, from what their manifests say: 'same', 'different', or 'unknown' when a manifest lists
// the file without its hash, e.g. the run was killed before it saved its manifest, or it keeps files in its project's
// bucket. Never show 'unknown' as the same. qaboard/same_content.py has the same rule, except for images
/** @type {(path: string, meta_1: ManifestFile, meta_2: ManifestFile) => 'same' | 'different' | 'unknown'} */
export const compare_data = (path, meta_1, meta_2) => {
  /** @param {string} key */
  const both = key => !!meta_1[key] && !!meta_2[key];
  /** @param {string} key */
  const equal = key => meta_1[key] === meta_2[key] ? 'same' : 'different';
  // a commit's artifacts sent to the server have a sha256, those in a shared storage a md5
  const hash = ['md5', 'sha256'].find(both);
  if (path.match(/\.(hex)$/)) {
    if (!same_attrs(meta_1, meta_2)) return 'different';
    if (both('md5_data')) return 'same';
    return hash ? equal(hash) : 'unknown';
  }
  // for images we ignore metadata, and only look at a hash of pixel values
  if (both('md5_data')) return equal('md5_data');
  if (hash) return equal(hash);
  return both('st_size') && meta_1.st_size !== meta_2.st_size ? 'different' : 'unknown';
}

/** @type {(path: string, meta_1: ManifestFile | null | undefined, meta_2: ManifestFile | null | undefined) => boolean} */
export const is_same_data = (path, meta_1, meta_2) => !!meta_1 && !!meta_2 && compare_data(path, meta_1, meta_2) === 'same';

// Images with the same pixels (md5_data) whose files differ, e.g. their metadata: the viewers show one image, but
// `qa check-bit-accuracy` compares the files' md5 and sees a difference (qaboard/bit_accuracy.py is_same_content)
/** @type {(path: string, meta_1: ManifestFile | null | undefined, meta_2: ManifestFile | null | undefined) => boolean} */
export const same_pixels_only = (path, meta_1, meta_2) => !path.match(/\.(hex)$/)
  && !!meta_1?.md5_data && meta_1.md5_data === meta_2?.md5_data
  && !!meta_1.md5 && !!meta_2.md5 && meta_1.md5 !== meta_2.md5;
