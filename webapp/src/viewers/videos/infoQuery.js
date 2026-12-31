// What the server reads from a video under /s/, for users who signed in: its streams, and its frames' timestamps (`times`)
import { http } from '../../api/http';

export const infoQuery = file => ({
  queryKey: ['video-info', file],
  queryFn: async ({ signal }) => (await http.get('/api/v1/output/video/info', { params: { video_url: file }, signal })).data,
  // until the file changes, and it's in the key with the run's directory
  staleTime: Infinity,
  retry: false,
});
