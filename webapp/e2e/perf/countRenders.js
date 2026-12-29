// Runs in the page before React: window.__renders counts the components that rendered, on production builds too, and
// window.__rendered_at is when some last did.
// React tells the DevTools' hook about each commit. A component rendered when its fiber has the PerformedWork flag; where
// a fiber kept its children, React skipped everything below.
export const countRenders = () => {
  const performed_work = 1;
  // functions, classes, forwardRef, memo (React's WorkTag)
  const components = new Set([0, 1, 11, 14, 15]);
  window.__renders = 0;
  window.__rendered_at = 0;
  const count = fiber => {
    const todo = [fiber];
    while (todo.length > 0) {
      const { tag, flags, child, alternate } = todo.pop();
      if (components.has(tag) && (flags & performed_work)) {
        window.__renders += 1;
        window.__rendered_at = performance.now();
      }
      if (alternate?.child === child) continue;
      for (let next = child; next; next = next.sibling) todo.push(next);
    }
  };
  window.__REACT_DEVTOOLS_GLOBAL_HOOK__ = {
    isDisabled: false, supportsFiber: true, renderers: new Map(), inject: () => 1,
    onCommitFiberRoot: (_, root) => count(root.current),
    onCommitFiberUnmount: () => {}, onPostCommitFiberRoot: () => {}, onScheduleFiberRoot: () => {},
  };
};
