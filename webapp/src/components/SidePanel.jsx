// A panel docked on the right of the page, under its fixed header, like an inspector: it's part of the layout
// (the content area gets narrower), it collapses to a rail of icons (one per section), and it can be resized.
// When the content area is too narrow, the open panel covers the page instead.
// On phones (narrowWindow.js) there is no rail: a button floats at the bottom of the screen and opens the panel as a
// sheet from the bottom, over the page, so the results get the whole width.
// Used by the commit page's View options.
import { useCallback, useEffect, useLayoutEffect, useRef, useState, useSyncExternalStore } from "react";
import styled from "styled-components";
import { Button, Classes, Collapse, Icon, Tag, Tooltip } from "@blueprintjs/core";

import { is_typing } from "./HelpSheet";
import { isPhone, siderSpace, useIsPhone, useSiderSpace } from "../siderState";
import { Heading } from "./headings";

// wide enough for a short label under each icon
export const rail_width = 56;
export const min_width = 260;
export const max_width = 480;
export const default_width = 300;
// Until users choose, the panel starts open when the content area has room for it and for the results
const open_by_default_from = 1500;
// Below this, the open panel covers the content instead of narrowing it
const overlay_below = 1000;

const expanded_key = 'controls-panel-expanded';
const width_key = 'view-options-width';
// The room the panel takes on the right of the content area it's in (see .qa-content-area in App.css)
const space_variable = '--qa-side-panel-space';
const bottom_space_variable = '--qa-side-panel-bottom-space';
// the floating button of phones: its height and the margins around it
const fab_room = 72;
const contentArea = element => element?.closest('.qa-content-area');

const clamp_width = width => Math.round(Math.min(max_width, Math.max(min_width, width)));
// A rail button's name has the word it shows (WCAG 2.5.3: people say what they see to click it): the whole word,
// "Config (Configuration)"
const rail_name = ({ title, short }) =>
  !short || title.toLowerCase().split(' ').includes(short.toLowerCase()) ? title : `${short} (${title})`;

const read = (key, fallback) => {
  try {
    const saved = localStorage.getItem(key);
    return saved !== null ? JSON.parse(saved) : fallback;
  } catch {
    return fallback;
  }
};
const write = (key, value) => {
  try {
    localStorage.setItem(key, JSON.stringify(value));
  } catch {
    // private browsing, storage full...
  }
};

// The content area: the window minus the app's sidebar (collapsed or not)
const subscribe = callback => {
  window.addEventListener('resize', callback);
  return () => window.removeEventListener('resize', callback);
};
const useContentWidth = () => {
  const sider_space = useSiderSpace();
  return useSyncExternalStore(subscribe, () => window.innerWidth - sider_space, () => 1440 - sider_space);
};

// Open or collapsed: the user's choice is remembered, else it depends on the room.
// On phones it starts closed, and opening it there isn't remembered: it covers the page.
export const useSidePanelExpanded = () => {
  const [expanded, setExpandedState] = useState(() => !isPhone() && read(expanded_key, window.innerWidth - siderSpace() >= open_by_default_from));
  const setExpanded = useCallback(value => {
    setExpandedState(value);
    if (!isPhone()) write(expanded_key, value);
  }, []);
  return [expanded, setExpanded];
};


const Aside = styled.aside`
  position: fixed;
  top: ${props => props.$top}px;
  right: 0;
  bottom: 0;
  z-index: 19;
  box-sizing: border-box;
  display: flex;
  flex-direction: column;
  background: var(--qa-surface);
  border-left: 1px solid var(--qa-border);
  /* dark theme: chrome, like the page and its headers, under the results' lighter cards */
  .bp6-dark & {
    background: var(--qa-background);
    border-left-color: var(--qa-border-subtle);
  }
  transition: width 150ms cubic-bezier(0.4, 0, 0.2, 1);
  &[data-resizing] {
    transition: none;
  }
  @media (prefers-reduced-motion: reduce) {
    transition: none;
  }
  &[data-overlay] {
    box-shadow: -4px 0 16px rgba(17, 20, 24, 0.2);
  }
  .bp6-dark &[data-overlay] {
    box-shadow: -4px 0 16px rgba(0, 0, 0, 0.5);
  }
  /* phones: a sheet from the bottom of the screen, as high as its sections, at most most of the screen */
  /* over the feedback button too */
  &[data-sheet] {
    z-index: 20;
    top: auto;
    left: 0;
    width: 100%;
    max-height: min(85dvh, calc(100dvh - ${props => props.$top}px));
    border-left: none;
    border-radius: 12px 12px 0 0;
    box-shadow: 0 -4px 16px rgba(17, 20, 24, 0.2);
    padding-bottom: env(safe-area-inset-bottom);
    transition: none;
  }
  .bp6-dark &[data-sheet] {
    box-shadow: 0 -4px 16px rgba(0, 0, 0, 0.5);
  }
  &[data-sheet] .side-panel-body {
    flex: 0 1 auto;
  }
`;

// Phones: behind the sheet, dims the page; a tap closes the sheet
const Backdrop = styled.div`
  position: fixed;
  inset: 0;
  z-index: 20;
  background: rgba(17, 20, 24, 0.4);
`;

// Phones: the button that opens the sheet, at the bottom of the screen in the middle (the feedback button is on the
// right), like a map app's "List" button
const FloatingButton = styled.div`
  position: fixed;
  left: 50%;
  bottom: calc(16px + env(safe-area-inset-bottom));
  transform: translateX(-50%);
  z-index: 19;
  .side-panel-fab {
    position: relative;
    display: flex;
    align-items: center;
    gap: 6px;
    min-height: 40px;
    padding: 0 16px;
    border: 1px solid var(--qa-border);
    border-radius: 20px;
    background: var(--qa-surface);
    box-shadow: 0 2px 8px rgba(17, 20, 24, 0.25);
    font: inherit;
    font-weight: 600;
    color: var(--qa-text);
    white-space: nowrap;
    cursor: pointer;
    &:focus-visible {
      outline: 2px solid var(--qa-intent-primary);
      outline-offset: 2px;
    }
  }
  .bp6-dark & .side-panel-fab {
    box-shadow: 0 2px 8px rgba(0, 0, 0, 0.6);
  }
`;

const Header = styled.div`
  flex: none;
  display: flex;
  align-items: center;
  gap: 4px;
  height: 40px;
  padding: 0 8px 0 16px;
  border-bottom: 1px solid var(--qa-border);
  .${Classes.HEADING} {
    margin: 0;
    font-size: 14px;
    font-weight: 600;
    white-space: nowrap;
  }
  .side-panel-actions {
    margin-left: auto;
    display: flex;
    align-items: center;
    gap: 2px;
  }
`;

// Only the body scrolls
const Body = styled.div.attrs({ className: 'side-panel-body' })`
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  overscroll-behavior: contain;
  scrollbar-width: thin;
  scrollbar-color: var(--qa-border) transparent;
`;

// A drag handle on the left edge: a line shows on hover, while dragging, or when focused
const ResizeHandle = styled.div`
  position: absolute;
  top: 0;
  bottom: 0;
  left: -4px;
  width: 8px;
  cursor: col-resize;
  touch-action: none;
  z-index: 1;
  &::after {
    content: "";
    position: absolute;
    top: 0;
    bottom: 0;
    left: 3px;
    width: 2px;
    background: transparent;
    transition: background 100ms;
  }
  &:hover::after, &[data-active]::after, &:focus-visible::after {
    background: var(--qa-intent-primary);
  }
  &:focus-visible {
    outline: none;
  }
`;

// Sections like Blueprint's compact Section: a small header that folds them, separated by lines
const SectionBlock = styled.section`
  & + & {
    border-top: 1px solid var(--qa-border);
  }
  scroll-margin-top: 0;
`;
const SectionHeader = styled.div`
  display: flex;
  align-items: center;
  gap: 4px;
  min-height: 36px;
  padding: 0 12px 0 8px;
  .side-panel-section-toggle {
    flex: 1;
    min-width: 0;
    display: flex;
    align-items: center;
    gap: 6px;
    align-self: stretch;
    padding: 0 8px;
    margin: 0;
    border: none;
    border-radius: 2px;
    background: none;
    font: inherit;
    font-size: 12px;
    font-weight: 600;
    color: var(--qa-text-muted);
    text-align: left;
    cursor: pointer;
    &:hover {
      color: var(--qa-text);
    }
    &:focus-visible {
      outline: 2px solid var(--qa-intent-primary);
      outline-offset: -2px;
    }
  }
`;
const SectionContent = styled.div`
  padding: 0 16px 16px;
`;

const Rail = styled.div`
  width: ${rail_width - 1}px;
  height: 100%;
  box-sizing: border-box;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 4px;
  padding: 4px 0 8px;
  .side-panel-rail-item {
    position: relative;
  }
  /* an icon and a short label under it: icons alone don't say what the sections are */
  .side-panel-rail-button {
    display: flex;
    flex-direction: column;
    align-items: center;
    gap: 2px;
    width: 50px;
    padding: 6px 2px 4px;
    border: none;
    border-radius: 3px;
    background: none;
    font: inherit;
    color: var(--qa-text-secondary);
    cursor: pointer;
    &:hover {
      color: var(--qa-text);
      background: var(--qa-hover);
    }
    &:focus-visible {
      outline: 2px solid var(--qa-intent-primary);
      outline-offset: -2px;
    }
  }
  .side-panel-rail-text {
    max-width: 100%;
    font-size: 10.5px;
    line-height: 1.2;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  .side-panel-separator {
    width: 20px;
    border-top: 1px solid var(--qa-border);
    margin: 2px 0;
  }
  .side-panel-rail-bottom {
    margin-top: auto;
  }
`;

// What differs from the defaults
export const ChangedDot = styled.span`
  position: absolute;
  /* at the icon's top right */
  top: 4px;
  right: 13px;
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: var(--qa-intent-primary);
  /* a ring of the panel's color */
  box-shadow: 0 0 0 2px var(--qa-surface);
  .bp6-dark & {
    box-shadow: 0 0 0 2px var(--qa-background);
  }
  pointer-events: none;
`;

const Kbd = ({ children }) => <kbd className={Classes.KEY} style={{ marginLeft: 6 }}>{children}</kbd>;

// A section's state, on hover of its rail icon
const SectionTooltip = ({ section }) => <div style={{ maxWidth: 260 }}>
  <div><strong>{section.title}</strong>{section.summary && <>: {section.summary}</>}</div>
  {section.changes.length > 0 && <div style={{ marginTop: 4, opacity: 0.8 }}>
    {section.summary_has_changes ? 'Differs from the defaults' : <>Changed: {section.changes.join(', ')}</>}
  </div>}
</div>;

export const ChangesTooltip = ({ changes }) => <div style={{ maxWidth: 260 }}>
  <div style={{ marginBottom: 4 }}>Changed from the project's defaults:</div>
  {changes.map(change => <div key={change}>{change}</div>)}
</div>;


/**
 * railLabel: under the expand button of the collapsed panel, e.g. "Options" (default: the title)
 * sections: [{ id, title, short, icon, summary, changes: [], summary_has_changes, meta, isOpen, content }]
 * onToggleSection(id), onOpenSection(id): a rail icon opens its section
 * changes: what differs from the defaults (a count in the header, its list on hover)
 * reset: { onClick, tooltip } when there is something to reset
 * scrollTo: { id }, a new object each time a section should be brought into view
 */
const SidePanel = ({
  title,
  railLabel,
  shortcut,
  top,
  expanded,
  setExpanded,
  sections,
  onToggleSection,
  onOpenSection,
  changes = [],
  reset,
  scrollTo,
  children,
}) => {
  const content_width = useContentWidth();
  const phone = useIsPhone();
  const overlay = phone || content_width < overlay_below;
  const [width, setWidth] = useState(() => clamp_width(read(width_key, default_width)));
  // While users drag its edge, only the panel follows the pointer: the content area makes room for it when they let go.
  // Laying out and painting thousands of results again at each move would be janky.
  const [drag_width, setDragWidth] = useState(null);
  const resizing = drag_width !== null;
  // After a click, the button clicked is gone: focus goes to its counterpart (expand <-> collapse)
  const toggle_ref = useRef(null);
  const focus_toggle = useRef(false);
  // a section to bring into view once open, after a click on its rail icon
  const scroll_target = useRef(null);
  const aside = useRef(null);

  // The content area makes room for the panel (only the rail when the open panel covers the page).
  // Set on the content area, the variable isn't inherited (see App.css): resizing doesn't restyle the whole page.
  const space = phone ? 0 : expanded && !overlay ? width : rail_width;
  // On phones, room at the bottom instead, so that the floating button doesn't cover the end of the page
  useLayoutEffect(() => {
    const area = contentArea(aside.current);
    area?.style.setProperty(space_variable, `${space}px`);
    if (phone) area?.style.setProperty(bottom_space_variable, `${fab_room}px`);
    return () => {
      area?.style.removeProperty(space_variable);
      area?.style.removeProperty(bottom_space_variable);
    };
  }, [space, phone]);
  // the content area follows the panel's width transition, but not on the first render
  useEffect(() => {
    const area = contentArea(aside.current);
    const frame = requestAnimationFrame(() => area?.setAttribute('data-side-panel-ready', ''));
    return () => {
      cancelAnimationFrame(frame);
      area?.removeAttribute('data-side-panel-ready');
    };
  }, []);

  const toggle = useCallback(({ focus = false } = {}) => {
    focus_toggle.current = focus;
    setExpanded(!expanded);
  }, [expanded, setExpanded]);

  // "o" shows or hides the panel, unless typing
  useEffect(() => {
    if (!shortcut) return;
    const onKeyDown = event => {
      if (event.key !== shortcut || event.ctrlKey || event.metaKey || event.altKey || event.defaultPrevented || event.repeat) return;
      if (is_typing(event.target)) return;
      event.preventDefault();
      toggle();
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [shortcut, toggle]);

  // Covering the page, Esc closes it
  useEffect(() => {
    if (!(expanded && overlay)) return;
    const onKeyDown = event => {
      if (event.key !== 'Escape' || event.defaultPrevented) return;
      setExpanded(false);
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [expanded, overlay, setExpanded]);

  useEffect(() => {
    const target = scroll_target.current ?? (expanded ? scrollTo?.id : null);
    scroll_target.current = null;
    if (expanded && target) {
      const section = document.getElementById(`side-panel-section-${target}`);
      section?.scrollIntoView?.({ block: 'start' });
      section?.querySelector('button')?.focus({ preventScroll: true });
    } else if (focus_toggle.current) {
      toggle_ref.current?.focus();
    }
    focus_toggle.current = false;
  }, [expanded, scrollTo]);

  // Resizing: drag the left edge, or focus it and use the arrows. Double-click goes back to the default width
  const updateWidth = value => {
    const clamped = clamp_width(value);
    setWidth(clamped);
    write(width_key, clamped);
  };
  const drag = useRef(null);
  const onPointerDown = event => {
    if (event.button !== 0) return;
    event.preventDefault();
    event.currentTarget.setPointerCapture?.(event.pointerId);
    drag.current = { x: event.clientX, width, last: width };
    setDragWidth(width);
  };
  const onPointerMove = event => {
    if (!drag.current) return;
    // kept here too: when users let go, the last move may not have rendered yet
    drag.current.last = clamp_width(drag.current.width + drag.current.x - event.clientX);
    setDragWidth(drag.current.last);
  };
  const onPointerUp = () => {
    if (!drag.current) return;
    updateWidth(drag.current.last);
    drag.current = null;
    setDragWidth(null);
  };
  const onResizeKey = event => {
    const step = event.shiftKey ? 64 : 16;
    const next = {
      ArrowLeft: width + step,
      ArrowRight: width - step,
      Home: max_width,
      End: min_width,
    }[event.key];
    if (next === undefined) return;
    event.preventDefault();
    updateWidth(next);
  };

  const changed_count = changes.length;

  if (!expanded && phone)
    return <FloatingButton ref={aside}>
      <button
        type="button"
        ref={toggle_ref}
        className="side-panel-fab"
        aria-label={`Show the ${title.toLowerCase()}${changed_count ? ` (${changed_count} changed from the defaults)` : ''}`}
        aria-expanded={false}
        onClick={() => toggle({ focus: true })}
      >
        <Icon icon="settings" aria-hidden />
        <span aria-hidden>{railLabel ?? title}</span>
        {changed_count > 0 && <Tag minimal round intent="primary" aria-hidden>{changed_count}</Tag>}
      </button>
    </FloatingButton>;

  if (!expanded)
    return <Aside ref={aside} $top={top} style={{ width: rail_width }} aria-label={title}>
      <Rail>
        <Tooltip content={<>Show the {title.toLowerCase()}{shortcut && <Kbd>{shortcut}</Kbd>}</>} placement="left">
          <button
            type="button"
            ref={toggle_ref}
            className="side-panel-rail-button"
            aria-label={`Show the ${title.toLowerCase()}`}
            aria-expanded={false}
            onClick={() => toggle({ focus: true })}
          >
            <Icon icon="chevron-left" aria-hidden />
            <span className="side-panel-rail-text" aria-hidden>{railLabel ?? title}</span>
          </button>
        </Tooltip>
        <div className="side-panel-separator" />
        {sections.map(section => <div className="side-panel-rail-item" key={section.id}>
          <Tooltip content={<SectionTooltip section={section} />} placement="left" hoverOpenDelay={150}>
            <button
              type="button"
              className="side-panel-rail-button"
              aria-label={`${rail_name(section)}: ${section.summary}${section.changes.length ? ' (changed)' : ''}`}
              onClick={() => {
                onOpenSection(section.id);
                scroll_target.current = section.id;
                setExpanded(true);
              }}
            >
              <Icon icon={section.icon} aria-hidden />
              <span className="side-panel-rail-text" aria-hidden>{section.short ?? section.title}</span>
            </button>
          </Tooltip>
          {section.changes.length > 0 && <ChangedDot data-testid={`changed-${section.id}`} />}
        </div>)}
        {reset && <div className="side-panel-rail-bottom">
          <Tooltip content={reset.tooltip} placement="left">
            <Button icon="reset" variant="minimal" aria-label="Reset" onClick={reset.onClick} />
          </Tooltip>
        </div>}
      </Rail>
    </Aside>;

  return <>{phone && <Backdrop onClick={() => setExpanded(false)} aria-hidden />}<Aside
    ref={aside}
    $top={top}
    style={phone ? undefined : { width: drag_width ?? width }}
    aria-label={title}
    data-overlay={overlay || undefined}
    data-sheet={phone || undefined}
    data-resizing={resizing || undefined}
  >
    {!phone && <ResizeHandle
      // a focusable separator is a widget, which <hr> can't be
      // oxlint-disable-next-line jsx-a11y/prefer-tag-over-role
      role="separator"
      aria-orientation="vertical"
      aria-label={`Resize the ${title.toLowerCase()}`}
      aria-valuenow={drag_width ?? width}
      aria-valuemin={min_width}
      aria-valuemax={max_width}
      tabIndex={0}
      title="Drag to resize. Double-click for the default width."
      data-active={resizing || undefined}
      onPointerDown={onPointerDown}
      onPointerMove={onPointerMove}
      onPointerUp={onPointerUp}
      onPointerCancel={onPointerUp}
      onDoubleClick={() => updateWidth(default_width)}
      onKeyDown={onResizeKey}
    />}
    <Header>
      <Heading look={6}>{title}</Heading>
      {changed_count > 0 && <Tooltip content={<ChangesTooltip changes={changes} />} placement="bottom">
        <Tag minimal round intent="primary" tabIndex={0} aria-label={`${changed_count} changed from the defaults`}>{changed_count}</Tag>
      </Tooltip>}
      <div className="side-panel-actions">
        {reset && <Tooltip content={reset.tooltip} placement="bottom">
          <Button icon="reset" text="Reset" variant="minimal" size="small" onClick={reset.onClick} />
        </Tooltip>}
        <Tooltip content={<>Collapse{shortcut && <Kbd>{shortcut}</Kbd>}</>} placement="bottom-end" disabled={phone}>
          <Button
            ref={toggle_ref}
            icon={phone ? "cross" : "chevron-right"}
            variant="minimal"
            size={phone ? "medium" : "small"}
            aria-label={`${phone ? 'Close' : 'Collapse'} the ${title.toLowerCase()}`}
            aria-expanded
            onClick={() => toggle({ focus: true })}
          />
        </Tooltip>
      </div>
    </Header>
    <Body>
      {children}
      {sections.map(section => <SectionBlock key={section.id} id={`side-panel-section-${section.id}`} aria-labelledby={`side-panel-toggle-${section.id}`}>
        <SectionHeader>
          <button
            type="button"
            id={`side-panel-toggle-${section.id}`}
            className="side-panel-section-toggle"
            aria-expanded={section.isOpen}
            aria-controls={`side-panel-content-${section.id}`}
            onClick={() => onToggleSection(section.id)}
          >
            <Icon icon={section.isOpen ? "chevron-down" : "chevron-right"} size={12} aria-hidden />
            {section.title}
          </button>
          {section.meta}
        </SectionHeader>
        <Collapse isOpen={section.isOpen}>
          <SectionContent id={`side-panel-content-${section.id}`}>{section.content}</SectionContent>
        </Collapse>
      </SectionBlock>)}
    </Body>
  </Aside></>;
};

export default SidePanel;
