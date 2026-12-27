/**
 * The usage event of robotics recordings: what happened to them, never their names or exact sizes
 * Run with: cd webapp && npx vitest run src/viewers/__tests__/recordingUsage
 */
import { screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router';

import { track } from '../../analytics';
import { renderWithProviders } from '../../test-utils';
import RecordingFileViewer from '../recording-viewer';

vi.mock('../../analytics', async original => ({ ...await original(), track: vi.fn() }));

it('sends the format and a range of sizes', async () => {
  const path = 'secret-robot/drive.mcap';
  renderWithProviders(<MemoryRouter><RecordingFileViewer output_new={{ id: 1, output_dir_url: '/s/1' }} path={path} manifests={{ new: { [path]: { st_size: 2_345_678_901 } } }} labels={{ new: 'fix', reference: 'main' }}/></MemoryRouter>);
  await screen.findByText('This recording is too large to open here');
  expect(track).toHaveBeenCalledTimes(1);
  const [event, properties] = track.mock.calls[0];
  expect(event).toBe('recording_open');
  expect(properties).toEqual({ outcome: 'too_large', format: 'mcap', size: 'over 2 GB', reference: false, anyway: false });
});
