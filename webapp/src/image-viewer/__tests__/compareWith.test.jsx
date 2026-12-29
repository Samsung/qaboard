import { describe, it, expect, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';

import { COMPARED_AS, CompareWithMenu, groupCandidates, matchCandidates, normalizeComparedAs } from '../compareWith';

const candidates = [
  { id: 'gt/0001.png', image: { iiif: '/iiif/2/gt%2F0001.png' }, label: 'gt/0001.png', group: 'Suggested', detail: 'Same name, in gt/' },
  { id: 'input.png', image: '/input.png', label: 'input.png', group: 'This run' },
  { id: 'debug/edges.png', image: '/debug/edges.png', group: 'This run' },
];

describe('compare with', () => {
  it('finds images by all the words of the query, in any order', () => {
    expect(matchCandidates(candidates, '').map(c => c.id)).toHaveLength(3);
    expect(matchCandidates(candidates, 'GT 0001').map(c => c.id)).toEqual(['gt/0001.png']);
    expect(matchCandidates(candidates, '0001 same').map(c => c.id)).toEqual(['gt/0001.png']);
    // without a label, the id
    expect(matchCandidates(candidates, 'edges').map(c => c.id)).toEqual(['debug/edges.png']);
    expect(matchCandidates(candidates, 'nothing')).toEqual([]);
  });

  it('groups them in the order the groups appear', () => {
    expect(groupCandidates(candidates).map(({ group, items }) => [group, items.length])).toEqual([['Suggested', 1], ['This run', 2]]);
  });

  const menu = (props = {}) => {
    const onSelect = vi.fn();
    const close = vi.fn();
    render(<CompareWithMenu reference="/ref.png" referenceName="reference" candidates={candidates} selected={null} onSelect={onSelect} close={close} {...props} />);
    return { onSelect, close };
  };

  it('lists the reference first, then the images by group', () => {
    menu();
    const options = screen.getAllByRole('option');
    expect(options.map(option => option.textContent)).toEqual([
      expect.stringContaining('reference'),
      expect.stringContaining('gt/0001.png'),
      expect.stringContaining('input.png'),
      expect.stringContaining('debug/edges.png'),
    ]);
    expect(options[0].getAttribute('aria-selected')).toBe('true');
    expect(screen.getByText('Suggested')).toBeTruthy();
  });

  it('picks with the arrows and Enter, or a click', () => {
    const { onSelect, close } = menu();
    const search = screen.getByRole('searchbox');
    fireEvent.keyDown(search, { key: 'ArrowDown' });
    fireEvent.keyDown(search, { key: 'Enter' });
    expect(onSelect).toHaveBeenLastCalledWith('gt/0001.png');
    expect(close).toHaveBeenCalled();
    fireEvent.click(screen.getByTitle('Compare with the reference'));
    expect(onSelect).toHaveBeenLastCalledWith(null);
  });

  it('filters as users type, and says when nothing matches', () => {
    const { onSelect } = menu({ selected: 'input.png' });
    const search = screen.getByRole('searchbox');
    fireEvent.change(search, { target: { value: 'edges' } });
    expect(screen.getAllByRole('option')).toHaveLength(1);
    fireEvent.keyDown(search, { key: 'Enter' });
    expect(onSelect).toHaveBeenLastCalledWith('debug/edges.png');
    fireEvent.change(search, { target: { value: 'nothing' } });
    expect(screen.queryAllByRole('option')).toHaveLength(0);
    expect(screen.getByText(/No image matches/)).toBeTruthy();
  });

  it('works without a reference', () => {
    menu({ reference: null });
    expect(screen.getAllByRole('option')).toHaveLength(3);
  });

  it('says where a pick applies, when the app gives options', () => {
    const onScopeChange = vi.fn();
    menu({ scopes: [{ value: 'all', label: 'All runs', title: 'Every run' }, { value: 'run', label: 'This run' }], scope: 'all', onScopeChange });
    expect(screen.getByRole('radio', { name: 'All runs' }).getAttribute('aria-checked')).toBe('true');
    fireEvent.click(screen.getByRole('radio', { name: 'This run' }));
    expect(onScopeChange).toHaveBeenCalledWith('run');
  });

  const ROLE = 'What the image picked is, with the reference';

  it('asks what the image picked is, with a reference', () => {
    const onAsChange = vi.fn();
    menu({ as: 'image', onAsChange });
    const group = screen.getByRole('radiogroup', { name: ROLE });
    expect(group).toBeTruthy();
    expect(screen.getByRole('radio', { name: 'Instead of it' }).getAttribute('aria-checked')).toBe('true');
    expect(screen.getByText(/takes its place/)).toBeTruthy();
    fireEvent.click(screen.getByRole('radio', { name: 'As the target of both' }));
    expect(onAsChange).toHaveBeenCalledWith('target');
  });

  it('shows the target picked, and its hint', () => {
    menu({ as: 'target', onAsChange: () => {} });
    expect(screen.getByRole('radio', { name: 'As the target of both' }).getAttribute('aria-checked')).toBe('true');
    expect(screen.getByText(/which is further/)).toBeTruthy();
  });

  it("doesn't ask without a reference", () => {
    menu({ reference: null, onAsChange: () => {} });
    expect(screen.queryByRole('radiogroup', { name: ROLE })).toBe(null);
  });

  it("doesn't ask when the viewer doesn't handle it", () => {
    menu({ as: 'target' });
    expect(screen.queryByRole('radiogroup', { name: ROLE })).toBe(null);
  });

  const NEW = { id: 'new', label: 'new', color: '#2d72d2' }, MAIN = { id: 'reference', label: 'main', color: '#9752fe' };
  const of_two = [
    { id: 'input', image: '/input.png', label: 'input', group: 'Suggested' },
    { id: 'a.png', image: '/new/a.png', label: 'a.png', source: NEW, group: 'Other files of new' },
    { id: 'only-new.png', image: '/new/only-new.png', label: 'only-new.png', source: NEW, group: 'Other files of new' },
    { id: 'main/a.png', image: '/main/a.png', label: 'a.png', source: MAIN, group: 'Other files of main' },
  ];
  const texts = () => screen.getAllByRole('option').map(option => option.title);

  it('lists the files of one run at a time, and finds those of all', () => {
    const { onSelect } = menu({ candidates: of_two });
    expect(texts()).toEqual(['Compare with the reference', 'input', 'new · a.png', 'new · only-new.png']);
    fireEvent.click(screen.getByRole('radio', { name: 'main' }));
    // the input is nobody's. Nothing was picked: nothing changes
    expect(texts()).toEqual(['Compare with the reference', 'input', 'main · a.png']);
    expect(onSelect).not.toHaveBeenCalled();
    fireEvent.change(screen.getByRole('searchbox'), { target: { value: 'a.png' } });
    expect(texts()).toEqual(['main · a.png', 'new · a.png']);
    fireEvent.change(screen.getByRole('searchbox'), { target: { value: 'new a.png' } });
    expect(texts()).toEqual(['new · a.png']);
  });

  it('switches to the same file of the other run, when it has it', () => {
    const { onSelect, close } = menu({ candidates: of_two, selected: 'a.png' });
    fireEvent.click(screen.getByRole('radio', { name: 'main' }));
    expect(onSelect).toHaveBeenCalledWith('main/a.png');
    // the menu stays open, to go back and forth
    expect(close).not.toHaveBeenCalled();
  });

  it("only lists the other run's files when it doesn't have the file picked", () => {
    const { onSelect } = menu({ candidates: of_two, selected: 'only-new.png' });
    fireEvent.click(screen.getByRole('radio', { name: 'main' }));
    expect(onSelect).not.toHaveBeenCalled();
    expect(texts()).toContain('main · a.png');
  });

  it("doesn't ask whose files with a single run", () => {
    menu({ candidates: of_two.slice(0, 3) });
    expect(screen.queryByText('Files of')).toBe(null);
  });

  it('reads what the image picked is from anything', () => {
    expect(COMPARED_AS.map(option => option.value)).toEqual(['image', 'beside', 'target']);
    for (const value of ['beside', 'target']) expect(normalizeComparedAs(value)).toBe(value);
    for (const value of ['image', undefined, null, 'other']) expect(normalizeComparedAs(value)).toBe('image');
  });
});
