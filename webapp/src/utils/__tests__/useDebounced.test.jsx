// Run with: cd webapp && npm test -- useDebounced
import { act, renderHook } from '@testing-library/react';
import { useState } from 'react';

import { useDebouncedText } from '../useDebounced';

test('a filter changed while the typed one waits is kept', () => {
  vi.useFakeTimers();
  const { result } = renderHook(() => {
    const [filters, setFilters] = useState({ search: '', project: '' });
    const [text, setText] = useDebouncedText(filters.search, search => setFilters({ ...filters, search }));
    return { filters, setFilters, text, setText };
  });
  act(() => result.current.setText('night'));
  act(() => result.current.setFilters({ ...result.current.filters, project: 'group/repo' }));
  act(() => vi.advanceTimersByTime(1000));
  expect(result.current.filters).toEqual({ search: 'night', project: 'group/repo' });
  // cleared from elsewhere: so is the text
  act(() => result.current.setFilters({ search: '', project: '' }));
  expect(result.current.text).toBe('');
});
