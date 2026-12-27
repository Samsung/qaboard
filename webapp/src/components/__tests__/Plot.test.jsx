import { render, screen } from '@testing-library/react';

import Plot from '../Plot';

vi.mock('../PlotlyPlot', () => ({ default: ({ style }) => <div data-testid="plot" style={style}/> }));

it('keeps its height when Plotly removes it from the layout', async () => {
  const layout = { height: 360 };
  const { rerender } = render(<Plot data={[]} layout={layout} style={{ width: '100%' }}/>);
  expect((await screen.findByTestId('plot')).style.height).toBe('360px');
  // what Plotly does when it follows its container's width
  delete layout.height;
  rerender(<Plot data={[{}]} layout={layout} style={{ width: '100%' }}/>);
  expect(screen.getByTestId('plot').style.height).toBe('360px');
  rerender(<Plot data={[{}]} layout={{ height: 220 }} style={{ width: '100%' }}/>);
  expect(screen.getByTestId('plot').style.height).toBe('220px');
});
