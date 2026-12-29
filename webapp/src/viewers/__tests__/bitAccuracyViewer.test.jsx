/**
 * Tests for the bit-accuracy viewer: comparing the files of two outputs.
 * Run with: cd webapp && npm test -- bitAccuracyViewer
 */
import { act, screen, fireEvent } from '@testing-library/react';
import { renderWithProviders as render, test_labels } from '../../test-utils';

import BitAccuracyViewer from '../bit_accuracy/bitAccuracyViewer';

// what files open with
vi.mock('../OutputViewer', () => ({
  OutputViewer: ({ path, type, side_by_side, image_mode }) => <div data-testid="viewer">{JSON.stringify({ path, type, side_by_side, image_mode })}</div>,
}));


const manifests = {
  new: {
    'same.txt': { md5: 'a', st_size: 1 },
    'dir/changed.txt': { md5: 'b', st_size: 2 },
    'dir/added.txt': { md5: 'c', st_size: 3 },
  },
  reference: {
    'same.txt': { md5: 'a', st_size: 1 },
    'dir/changed.txt': { md5: 'B', st_size: 2 },
    'removed.txt': { md5: 'd', st_size: 4 },
  },
};
const output_new = { id: 1, output_dir_url: '/s/new', metrics: {} };
const output_ref = { id: 2, output_dir_url: '/s/ref', metrics: {} };

const deep_freeze = o => {
  Object.values(o).forEach(v => typeof v === 'object' && v !== null && deep_freeze(v));
  return Object.freeze(o);
};


describe('BitAccuracyViewer', () => {
  it('shows only the files that differ, without mutating the manifests', () => {
    render(<BitAccuracyViewer manifests={deep_freeze(structuredClone(manifests))} output_new={output_new} output_ref={output_ref} />);
    expect(screen.getByText('dir')).toBeInTheDocument();
    expect(screen.getByText('removed.txt')).toBeInTheDocument();
    expect(screen.queryByText('same.txt')).not.toBeInTheDocument();
    // folders are collapsed
    expect(screen.queryByText('changed.txt')).not.toBeInTheDocument();
    expect(screen.queryByText('Bit-accurate')).not.toBeInTheDocument();
  });

  it("lists QA-Board's own files only with all the files, never checked for bit-accuracy", () => {
    const own = {
      'log.txt': { md5: 'l' }, 'log.lsf.txt': { md5: 'f' }, 'log.dask.txt': { md5: 'd' }, 'log.attempt1.txt': { md5: 'a' },
      'log.attempt1.lsf.txt': { md5: 'b' }, 'latest_attempt.txt': { md5: 'n' }, 'system.series.json': { md5: 's' },
      '.system.series.json.tmp': { md5: 't' },
    };
    const ref = Object.fromEntries(Object.keys(own).map(path => [path, { md5: 'other' }]));
    const same = { 'same.txt': { md5: 'a', st_size: 1 } };
    const props = {
      manifests: { new: { ...same, ...own, 'log.mine.txt': { md5: 'x' } }, reference: { ...same, ...ref, 'log.mine.txt': { md5: 'x' } } },
      output_new, output_ref, expand_all: true,
    };
    // by default: the changed files, and QA-Board's are in Logs
    const { rerender } = render(<BitAccuracyViewer {...props}/>);
    Object.keys(own).forEach(path => expect(screen.queryByText(path)).not.toBeInTheDocument());
    expect(screen.getByText('Bit-accurate')).toBeInTheDocument();
    // all the files: theirs too, which don't change whether the run is bit-accurate
    rerender(<BitAccuracyViewer {...props} show_all_files/>);
    Object.keys(own).forEach(path => expect(screen.getByText(path)).toBeInTheDocument());
    expect(screen.getByText('log.mine.txt')).toBeInTheDocument();
    expect(screen.getByText('same.txt')).toBeInTheDocument();
    expect(screen.getByText('Bit-accurate')).toBeInTheDocument();
    expect(screen.getAllByText('not checked')).toHaveLength(Object.keys(own).length);
  });

  it("says it can't tell for files without a hash, never that they're the same", () => {
    // e.g. the new run was killed before it saved its manifest: it lists the sizes only
    const hashed = { 'same.txt': { md5: 'a', st_size: 1 }, 'dir/out.png': { md5: 'b', st_size: 2 } };
    const props = {
      manifests: { new: { ...hashed, 'dir/out.png': { st_size: 2 } }, reference: hashed },
      output_new, output_ref, expand_all: true,
    };
    const { rerender } = render(<BitAccuracyViewer {...props}/>);
    expect(screen.getByText('out.png')).toBeInTheDocument();
    expect(screen.getByText('no hash')).toBeInTheDocument();
    expect(screen.queryByText('Bit-accurate')).not.toBeInTheDocument();
    expect(screen.queryByText('same.txt')).not.toBeInTheDocument();
    rerender(<BitAccuracyViewer {...props} files_filter="diff:dir"/>);
    expect(screen.queryByText('out.png')).not.toBeInTheDocument();
    rerender(<BitAccuracyViewer {...props} files_filter="unknown:dir"/>);
    expect(screen.getByText('out.png')).toBeInTheDocument();
    rerender(<BitAccuracyViewer {...props} collapse_runs/>);
    expect(screen.getByText("1 can't tell (no hash)")).toBeInTheDocument();
  });

  it('expands folders', () => {
    const { container } = render(<BitAccuracyViewer manifests={manifests} output_new={output_new} output_ref={output_ref} />);
    fireEvent.click(container.querySelector('.bp6-tree-node-caret'));
    expect(screen.getByText('changed.txt')).toBeInTheDocument();
    expect(screen.getByText('added.txt')).toBeInTheDocument();
  });

  it('can show all files, expanded', () => {
    render(<BitAccuracyViewer manifests={manifests} output_new={output_new} output_ref={output_ref} show_all_files expand_all />);
    expect(screen.getByText('same.txt')).toBeInTheDocument();
    expect(screen.getByText('changed.txt')).toBeInTheDocument();
  });

  it('collapses runs, and shows or hides the files of one run', () => {
    const { rerender } = render(<BitAccuracyViewer manifests={manifests} output_new={output_new} output_ref={output_ref} collapse_runs />);
    expect(screen.queryByText('removed.txt')).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /3 files/ }));
    expect(screen.getByText('removed.txt')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /3 files/ }));
    expect(screen.queryByText('removed.txt')).not.toBeInTheDocument();
    // changing the option resets what users chose per run
    fireEvent.click(screen.getByRole('button', { name: /3 files/ }));
    rerender(<BitAccuracyViewer manifests={manifests} output_new={output_new} output_ref={output_ref} collapse_runs={false} />);
    expect(screen.getByText('removed.txt')).toBeInTheDocument();
    rerender(<BitAccuracyViewer manifests={manifests} output_new={output_new} output_ref={output_ref} collapse_runs />);
    expect(screen.queryByText('removed.txt')).not.toBeInTheDocument();
  });

  it('filters files', () => {
    render(<BitAccuracyViewer manifests={manifests} output_new={output_new} output_ref={output_ref} files_filter="added" />);
    expect(screen.getByText('added.txt')).toBeInTheDocument();
    expect(screen.queryByText('changed.txt')).not.toBeInTheDocument();
  });

  it('tells when outputs are bit-accurate', () => {
    render(<BitAccuracyViewer manifests={{ new: manifests.reference, reference: manifests.reference }} output_new={output_new} output_ref={output_ref} show_all_files />);
    expect(screen.getByText('Bit-accurate')).toBeInTheDocument();
  });

  it('waits for the files instead of saying there are none', () => {
    render(<BitAccuracyViewer manifests={{}} output_new={output_new} output_ref={output_ref} files_loading />);
    expect(screen.getByRole('progressbar')).toBeInTheDocument();
    expect(screen.queryByText(/No differences/)).not.toBeInTheDocument();
  });

  it('downloads the new or reference file, under their names, from a menu that opens on click', async () => {
    const labels = { new: 'ISP v2', reference: 'v1.4', colors: test_labels.colors };
    const { container, unmount } = render(<BitAccuracyViewer manifests={manifests} output_new={output_new} output_ref={output_ref} show_all_files />);
    const size = screen.getByRole('button', { name: 'Download same.txt, 1 B' });
    // pointing at the size opens nothing
    vi.useFakeTimers();
    fireEvent.mouseEnter(size);
    fireEvent.mouseOver(size);
    await act(() => vi.advanceTimersByTimeAsync(1000));
    expect(screen.queryByText('Download (new)')).not.toBeInTheDocument();
    vi.useRealTimers();
    fireEvent.click(size);
    expect(await screen.findByText('Download (new)')).toBeInTheDocument();
    expect(screen.getByText('Download (reference)')).toBeInTheDocument();
    // the click doesn't select the file
    expect(container.querySelector('.bp6-tree-node-selected')).toBeNull();
    unmount();
    render(<BitAccuracyViewer manifests={manifests} output_new={output_new} output_ref={output_ref} show_all_files labels={labels} />);
    fireEvent.click(screen.getByRole('button', { name: 'Download same.txt, 1 B' }));
    expect(await screen.findByText('Download (ISP v2)')).toBeInTheDocument();
    expect(screen.getByText('Download (v1.4)')).toBeInTheDocument();
  });

  it("tags the files of a commit's artifacts that are in git", () => {
    const files = { 'run.py': { sha256: 'a', st_size: 1, in_git: true }, 'app.bin': { sha256: 'b', st_size: 1, in_git: false }, 'old.bin': { sha256: 'c', st_size: 1 } };
    render(<BitAccuracyViewer manifests={{ new: files, reference: files }} output_new={output_new} output_ref={output_ref} show_all_files/>);
    expect(screen.getAllByText('in git')).toHaveLength(1);
    expect(screen.queryByText('no hash')).not.toBeInTheDocument();
  });

  it('says why no file is shown', () => {
    const { rerender } = render(<BitAccuracyViewer manifests={{ new: manifests.reference, reference: manifests.reference }} output_new={output_new} output_ref={output_ref} />);
    expect(screen.getByText(/No differences with the reference/)).toBeInTheDocument();
    rerender(<BitAccuracyViewer manifests={manifests} output_new={output_new} output_ref={output_ref} files_filter="nothing-matches" />);
    expect(screen.getByText('No file matches the filter')).toBeInTheDocument();
  });

  describe('opens files like the visualizations of the project', () => {
    const files = { 'curves.json': { md5: 'a', st_size: 1 }, 'out.png': { md5: 'b', st_size: 1 }, 'notes.txt': { md5: 'c', st_size: 1 } };
    const visualizations = [
      { name: 'Output', path: 'out.png' },
      { name: 'Curves', path: ':name.json', type: 'plotly/json', side_by_side: false, image_mode: 'wipe' },
      { name: 'Also curves', path: 'curves.json', type: 'series' },
    ];
    const open = (file, props) => {
      render(<BitAccuracyViewer manifests={{ new: files }} output_new={output_new} show_all_files visualizations={visualizations} {...props}/>);
      fireEvent.click(screen.getByText(file));
    };
    const viewer = () => JSON.parse(screen.getByTestId('viewer').textContent);

    it('with the viewer and options of the first that matches, and says which', () => {
      open('curves.json');
      expect(viewer()).toEqual({ path: 'curves.json', type: 'plotly/json', side_by_side: false, image_mode: 'wipe' });
      expect(screen.getByText('Curves')).toBeInTheDocument();
    });

    it("lets the page's controls win, like on the runs' cards", () => {
      open('curves.json', { image_mode: 'single' });
      expect(viewer().image_mode).toBe('single');
    });

    it('or as text, to diff it line by line', () => {
      open('curves.json');
      fireEvent.click(screen.getByRole('button', { name: 'Show as text' }));
      expect(viewer()).toEqual({ path: 'curves.json', type: 'text/plain' });
      fireEvent.click(screen.getByRole('button', { name: 'Show in its viewer' }));
      expect(viewer().type).toBe('plotly/json');
    });

    it("says nothing when the visualization doesn't change how the file opens, or there's none", () => {
      open('out.png');
      expect(viewer()).toEqual({ path: 'out.png' });
      expect(screen.queryByText(/Shown as in/)).not.toBeInTheDocument();
      fireEvent.click(screen.getByText('notes.txt'));
      expect(viewer()).toEqual({ path: 'notes.txt' });
      expect(screen.queryByRole('button', { name: 'Show as text' })).not.toBeInTheDocument();
    });
  });
});
