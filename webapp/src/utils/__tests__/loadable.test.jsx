import { render, screen } from '@testing-library/react';
import { loadable } from '../loadable';
import { ErrorBoundary } from '../../components/ErrorBoundary';

const Hello = ({ name }) => <p>Hello {name}</p>;
const fallback = () => <p>Loading</p>;

test('shows the placeholder, then the component once its code is there', async () => {
  const Loadable = loadable(async () => ({ default: Hello }), { fallback });
  render(<Loadable name="Alice"/>);
  expect(screen.getByText('Loading')).toBeInTheDocument();
  expect(await screen.findByText('Hello Alice')).toBeInTheDocument();
});

test('once loaded, renders at once: no placeholder', async () => {
  const loader = vi.fn(async () => ({ default: Hello }));
  const Loadable = loadable(loader, { fallback });
  await Loadable.preload();
  render(<Loadable name="Bob"/>);
  expect(screen.getByText('Hello Bob')).toBeInTheDocument();
  expect(loader).toHaveBeenCalledTimes(1);
});

test('a failed load goes to the error boundary, and the next time asks again', async () => {
  vi.spyOn(console, 'error').mockImplementation(() => {});
  const loader = vi.fn().mockRejectedValueOnce(new Error('The network is down')).mockResolvedValue({ default: Hello });
  const Loadable = loadable(loader, { fallback });
  // preloading doesn't report it
  await Loadable.preload();
  loader.mockRejectedValueOnce(new Error('The network is down'));
  const { unmount } = render(<ErrorBoundary fallback={({ error }) => <p>Error: {error.message}</p>}><Loadable name="Carol"/></ErrorBoundary>);
  expect(await screen.findByText('Error: The network is down')).toBeInTheDocument();
  unmount();
  render(<Loadable name="Carol"/>);
  expect(await screen.findByText('Hello Carol')).toBeInTheDocument();
  expect(loader).toHaveBeenCalledTimes(3);
});
