// Blueprint's Breadcrumbs, without an item for screen readers that isn't one: they measure the room left with an empty
// div in their list, where only list items can be (axe's `list` rule).
import { useEffect, useRef } from "react";
import { Breadcrumbs as BlueprintBreadcrumbs, Classes } from "@blueprintjs/core";

export const Breadcrumbs = props => {
  const root = useRef(null);
  // Blueprint has no prop for it
  useEffect(() => {
    root.current.querySelector(`.${Classes.OVERFLOW_LIST_SPACER}`)?.setAttribute('aria-hidden', 'true');
  });
  return <div ref={root} style={{ minWidth: 0 }}><BlueprintBreadcrumbs {...props}/></div>;
};
