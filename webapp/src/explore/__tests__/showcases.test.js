/**
 * "Things to try" (web.showcases): which are a project's, and the icon of what their link opens.
 * Run with: cd webapp && npm test -- showcases
 */
import { showcase_icon, showcases_of } from '../showcases';


describe('showcases', () => {
  it("keeps a project's, in their order, with a title and a link", () => {
    const showcases = [
      { project: 'a/b', title: 'One', link: '/a/b' },
      { project: 'a/c', title: 'Other', link: '/a/c' },
      { project: 'a/b', title: '', link: '/a/b/x' },
      { project: 'a/b', title: 'Two', link: '/a/b/trends' },
    ];
    expect(showcases_of(showcases, 'a/b').map(s => s.title)).toEqual(['One', 'Two']);
    expect(showcases_of(undefined, 'a/b')).toEqual([]);
  });

  it('shows what links open', () => {
    expect(showcase_icon('/a/b/commit/abc?selected_views=output-list&reference=def')).toBe('media');
    expect(showcase_icon('/a/b/commit/abc?selected_views=table-compare')).toBe('heat-grid');
    expect(showcase_icon('/a/b/commit/abc?selected_views=optimization')).toBe('predictive-analysis');
    expect(showcase_icon('/a/b/commit/abc')).toBe('dashboard');
    expect(showcase_icon('/a/b/history/main')).toBe('timeline-line-chart');
    expect(showcase_icon('/a/b/trends')).toBe('timeline-line-chart');
    expect(showcase_icon('/a/b/runs/sweeps/lr')).toBe('lab-test');
    expect(showcase_icon('/a/b/milestone/3-release')).toBe('flag');
    expect(showcase_icon('/a/b')).toBe('arrow-right');
  });
});
