import { fireEvent, render, screen } from '@testing-library/react';

import { SortHeader, nextSort, readSortParam, sortParam, sortRows, useSort } from '../sortable';


describe('sorting tables', () => {
  it('turns the sorted column around, and starts others in their direction', () => {
    expect(nextSort(null, 'name')).toEqual({ key: 'name', desc: false });
    expect(nextSort(null, 'size', 'desc')).toEqual({ key: 'size', desc: true });
    expect(nextSort({ key: 'size', desc: true }, 'size', 'desc')).toEqual({ key: 'size', desc: false });
    expect(nextSort({ key: 'size', desc: true }, 'name')).toEqual({ key: 'name', desc: false });
    expect(sortParam({ key: 'created_date', desc: true })).toBe('-created_date');
    expect(readSortParam('-created_date')).toEqual({ key: 'created_date', desc: true });
    expect(readSortParam('')).toBe(null);
  });

  it('sorts numbers, text and dates, empty values last either way, ties in their order', () => {
    const rows = [
      { id: 1, n: 10, name: 'b', at: '2026-01-02T00:00:00Z' },
      { id: 2, n: null, name: '', at: null },
      { id: 3, n: 9, name: 'A10', at: '2026-03-01T00:00:00Z' },
      { id: 4, n: 10, name: 'a2', at: '2025-12-31T00:00:00Z' },
    ];
    const ids = sort => sortRows(rows, sort).map(r => r.id);
    expect(ids({ key: 'n', desc: false })).toEqual([3, 1, 4, 2]);
    expect(ids({ key: 'n', desc: true })).toEqual([1, 4, 3, 2]);
    // whatever the case, numbers in names as numbers
    expect(ids({ key: 'name', desc: false })).toEqual([4, 3, 1, 2]);
    expect(ids({ key: 'at', desc: true })).toEqual([3, 1, 4, 2]);
    expect(sortRows(rows, null)).toBe(rows);
  });

  it('has headers that say how the table is sorted', () => {
    const Table = () => {
      const [sort, onSort] = useSort();
      return <table><thead><tr>
        <SortHeader column="name" sort={sort} onSort={onSort}>Name</SortHeader>
        <SortHeader column="size" sort={sort} onSort={onSort} numeric>Size</SortHeader>
      </tr></thead></table>;
    };
    render(<Table/>);
    const size = screen.getByRole('columnheader', { name: 'Size' });
    expect(size).toHaveAttribute('aria-sort', 'none');
    fireEvent.click(screen.getByRole('button', { name: 'Size' }));
    expect(size).toHaveAttribute('aria-sort', 'descending');
    fireEvent.click(screen.getByRole('button', { name: 'Size' }));
    expect(size).toHaveAttribute('aria-sort', 'ascending');
    fireEvent.click(screen.getByRole('button', { name: 'Name' }));
    expect(screen.getByRole('columnheader', { name: 'Name' })).toHaveAttribute('aria-sort', 'ascending');
    expect(size).toHaveAttribute('aria-sort', 'none');
  });
});
