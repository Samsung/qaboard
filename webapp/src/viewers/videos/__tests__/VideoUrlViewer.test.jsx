// Inputs' videos: with the frame times of the file. Run with: cd webapp && npm test -- --run src/viewers/videos
import { render, screen, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';

import { http } from '../../../api/http';
import { useUser } from '../../../hooks/server';
import { VideoUrlViewer } from '../VideoUrlViewer';

vi.mock('../../../hooks/server', () => ({ useUser: vi.fn() }));
vi.mock('../../../api/http', () => ({ http: { get: vi.fn() } }));
vi.mock('../VideoCompare', () => ({ VideoCompare: ({ video, infoLoading }) => <output>{JSON.stringify({ ...video, infoLoading })}</output> }));

const open = src => render(<QueryClientProvider client={new QueryClient()}><VideoUrlViewer src={src}/></QueryClientProvider>);
beforeEach(() => {
  http.get.mockReset().mockResolvedValue({ data: { times: [0, 0.1, 0.35] } });
  useUser.mockReturnValue({ is_logged: true });
});

test('has the times of its frames', async () => {
  open('/s/inputs/a.mp4');
  expect(screen.getByText(/"infoLoading":true/)).toBeInTheDocument();
  expect(await screen.findByText(/"times":\[0,0.1,0.35\]/)).toBeInTheDocument();
  expect(http.get.mock.lastCall).toMatchObject(['/api/v1/output/video/info', { params: { video_url: '/s/inputs/a.mp4' } }]);
});

test('the viewer estimates them for visitors, and for files the server does not read', async () => {
  useUser.mockReturnValue({ is_logged: false });
  open('/s/inputs/a.mp4');
  useUser.mockReturnValue({ is_logged: true });
  open('blob:abc');
  expect(http.get).not.toHaveBeenCalled();
  expect(screen.getAllByText(/"infoLoading":false/)).toHaveLength(2);
  http.get.mockRejectedValue(new Error('403'));
  open('/s/inputs/b.mp4');
  await waitFor(() => expect(screen.getAllByText(/"infoLoading":false/)).toHaveLength(3));
});
