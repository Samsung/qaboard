// What the viewer says of volumes. What it draws: e2e/volumes.spec.js
import fs from 'node:fs';
import path from 'node:path';
import { screen } from '@testing-library/react';

import { OutputViewer } from '../../OutputViewer';
import { renderWithProviders } from '../../../test-utils';

vi.mock('../../../components/MonacoEditor', () => ({
  default: ({ value }) => <pre data-testid="editor">{value}</pre>,
  MonacoDiffEditor: ({ original, value }) => <pre data-testid="diff">{original} ➡️ {value}</pre>,
  preloadMonaco: () => {},
}));

const fixture = name => fs.readFileSync(path.join(import.meta.dirname, '../../../../../tests/fixtures/volumes', name));
const files = {
  '/new/map.mrc': fixture('mrcfile.float32.big_endian.mrc'),
  '/new/scan.nii': fixture('nibabel.int32.nii'),
  '/new/firmware.map': 'Memory Configuration, new',
  '/ref/firmware.map': 'Memory Configuration, before',
};
beforeEach(() => {
  // jsdom has no canvas: nothing is drawn
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue(null);
  vi.stubGlobal('fetch', vi.fn(async url => url in files ? new Response(files[url]) : new Response('', { status: 404, statusText: 'NOT FOUND' })));
});
afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});
const render = (file, props) => renderWithProviders(<OutputViewer path={file} output_new={{ id: 1, output_dir_url: '/new' }} {...props}/>);

describe('the volume viewer', () => {
  it('opens MRC maps, in ångströms', async () => {
    render('map.mrc');
    expect(await screen.findByText('5 × 4 × 3 voxels · 1.06 × 1.25 × 2 Å · float32')).toBeInTheDocument();
    expect(screen.getByText(/, 2 Å$/)).toBeInTheDocument();
  });

  it('writes the unit the project says', async () => {
    const { unmount } = render('scan.nii', { unit: 'nm' });
    expect(await screen.findByText(/0.5 × 0.75 × 2 nm/)).toBeInTheDocument();
    unmount();
    render('scan.nii', { unit: 'um' });
    expect(await screen.findByText(/0.5 × 0.75 × 2 µm/)).toBeInTheDocument();
  });

  it("shows a linker's .map file as text", async () => {
    render('firmware.map', { output_ref: { id: 2, output_dir_url: '/ref' } });
    expect(await screen.findByTestId('diff')).toHaveTextContent('Memory Configuration, before ➡️ Memory Configuration, new');
  });
});
