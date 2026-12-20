/**
 * What the export dialog makes of the folders people paste, and where the server lets them export (utils/paths.js)
 * Run with: cd webapp && npm test -- utils/
 */
import { setPathMappings, pasted_path, is_windows_path, windows_roots, windows_to_linux, exportDestinations, likely_windows, path_to_windows, input_file_path, in_input_buckets, readsFolders } from '../paths';

afterEach(() => {
  setPathMappings([]);
  vi.restoreAllMocks();
});

describe('Folders people paste', () => {
  it('drops the spaces and quotes around them, like the server (qaboard/compat.py pasted_path)', () => {
    expect(pasted_path(' "\\\\netapp\\algo\\x" ')).toBe('\\\\netapp\\algo\\x');
    expect(pasted_path("'/algo/x'")).toBe('/algo/x');
    expect(pasted_path('a "b" c')).toBe('a "b" c');
    expect(pasted_path('"')).toBe('"');
    expect(pasted_path(undefined)).toBe('');
  });

  it('tells Windows paths: drive letters, shares, backslashes', () => {
    for (const path of ['C:\\x', 'c:/x', 'C:', '\\\\server\\share', '//server/share', 'folder\\sub'])
      expect(is_windows_path(path)).toBe(true);
    for (const path of ['/algo/x', 'relative/x', '///x', 'C:x'])
      expect(is_windows_path(path)).toBe(false);
  });

  it('maps them on the shares and drives the server knows, in any case, either slash', () => {
    setPathMappings([['\\\\NetApp\\Algo\\', '/algo/'], ['Z:', '/stage']]);
    expect(windows_roots()).toEqual(['\\\\NetApp\\Algo', 'Z:']);
    expect(windows_to_linux('//netapp/ALGO/x\\y')).toBe('/algo/x/y');
    expect(windows_to_linux('z:\\x')).toBe('/stage/x');
    expect(windows_to_linux('\\\\netapp\\algo2\\x')).toBeNull();
  });
});

describe('Where people export', () => {
  it("is what the server says, else folders where people open its folders, zips elsewhere", () => {
    expect(exportDestinations({ exports: { destinations: ['zip', 'bucket'] } })).toEqual(['zip', 'bucket']);
    expect(exportDestinations({ storage: { shared_paths: true } })).toEqual(['folder']);
    expect(exportDestinations({ storage: { shared_paths: false }, exports: null })).toEqual(['zip']);
  });

  it("guesses the person's computer from the browser", () => {
    const platform = vi.spyOn(window.navigator, 'platform', 'get').mockReturnValue('Win32');
    expect(likely_windows()).toBe(true);
    platform.mockReturnValue('MacIntel');
    expect(likely_windows()).toBe(false);
  });
});


describe('Inputs in buckets', () => {
  it('are named by a path of the server, when a connected bucket reaches them', () => {
    const buckets = ['s3://team-datasets/camera/', 's3://other/'];
    expect(input_file_path('s3://team-datasets/camera/', '/night/a.png', buckets)).toBe('/qaboard-bucket-inputs/team-datasets/camera/night/a.png');
    expect(input_file_path('s3://other', 'a.png', buckets)).toBe('/qaboard-bucket-inputs/other/a.png');
    expect(in_input_buckets('s3://team-datasets/camera-2', 'a.png', buckets)).toBe(false);
    expect(input_file_path('s3://team-datasets/elsewhere', 'a.png', buckets)).toBeNull();
    expect(input_file_path('s3://team-datasets/camera', 'a.png', undefined)).toBeNull();
    // folders are what they were
    expect(input_file_path('/mnt/data/', 'a.png', buckets)).toBe('/mnt/data/a.png');
    expect(input_file_path('tests/data', 'a.png', buckets)).toBeNull();
  });

  it('keep their URL as a Windows path', () => {
    setPathMappings([['\\\\netapp\\algo', '/algo']]);
    expect(path_to_windows('s3://team-datasets/camera/a.png')).toBe('s3://team-datasets/camera/a.png');
    expect(path_to_windows('/algo/a/b.png')).toBe('\\\\netapp\\algo\\a\\b.png');
    setPathMappings([]);
  });

  it('servers say whether they read the folders runs read', () => {
    expect(readsFolders({ storage: { shared_paths: true } })).toBe(true);
    expect(readsFolders({ storage: { shared_paths: false, data_folders: true } })).toBe(true);
    expect(readsFolders({ storage: { shared_paths: false, data_folders: false } })).toBe(false);
  });
});
