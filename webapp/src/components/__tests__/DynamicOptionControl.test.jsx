import { render, screen } from '@testing-library/react';

import { configureOption } from '../../utils/dynamicOptions';
import DynamicOptionControl from '../DynamicOptionControl';

const option = values => configureOption({ name: 'stage' }, values);

describe('the marks of the values that changed', () => {
  it('are under the steps of a slider', () => {
    render(<DynamicOptionControl name="stage" label="Stage" option={option(['0', '1', '2'])} selectedValue="1" onChange={() => {}} changes={{ 0: 'same', 1: 'different' }}/>);
    expect(screen.getByTitle('0: identical to the reference')).toHaveStyle({ left: '0%' });
    expect(screen.getByTitle('1: differs from the reference')).toHaveStyle({ left: '50%' });
    expect(screen.queryByTitle(/^2/)).toBeNull();
    // for screen readers too
    expect(screen.getByRole('slider', { name: 'Stage' })).toHaveAttribute('aria-valuetext', '1, differs from the reference');
  });

  it('are in the menu when the values have names', () => {
    render(<DynamicOptionControl name="stage" label="Stage" option={option(['raw', 'denoise'])} selectedValue="raw" onChange={() => {}} changes={{ raw: 'same', denoise: 'different' }}/>);
    expect(screen.getAllByRole('option').map(element => element.textContent)).toEqual(['raw', 'denoise (differs)']);
  });
});
