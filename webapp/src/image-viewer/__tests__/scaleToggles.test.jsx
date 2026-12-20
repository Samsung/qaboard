import { describe, it, expect, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';

import { ScaleToggles } from '../panels';

describe("the histogram's scales", () => {
  it('shows the buttons asked for, and says what changes', () => {
    const onChange = vi.fn();
    const { rerender } = render(<ScaleToggles logY={false} each={false} expanded={false} onChange={onChange} />);
    expect(screen.queryByRole('button', { name: 'log x' })).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'fit each' }));
    expect(onChange).toHaveBeenLastCalledWith({ each: true });
    fireEvent.click(screen.getByRole('button', { name: 'Taller histogram' }));
    expect(onChange).toHaveBeenLastCalledWith({ expanded: true });
    rerender(<ScaleToggles logY={false} each expanded onChange={onChange} />);
    expect(screen.getByRole('button', { name: 'fit each' })).toHaveAttribute('aria-pressed', 'true');
    fireEvent.click(screen.getByRole('button', { name: 'Shorter histogram' }));
    expect(onChange).toHaveBeenLastCalledWith({ expanded: false });
  });

  it('has no fit each or expand button when the histogram has none', () => {
    render(<ScaleToggles logX logY onChange={() => {}} />);
    expect(screen.getAllByRole('button').map(b => b.textContent)).toEqual(['log x', 'log y']);
  });
});
