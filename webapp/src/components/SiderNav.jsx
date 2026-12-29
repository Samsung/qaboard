// The sidebar's navigation (sider/AppSider.jsx): lists of links, and entries with pages under them that a button shows.
// Blueprint's menu look, without its menu roles: the sidebar is navigation, not an application menu.
// - NavLink: a link (or, without href, a button) drawn like a Blueprint MenuItem
// - NavList: a list of them, each in a <li>
// - NavDisclosure: an entry whose button (aria-expanded; click, Enter or Space) shows its pages, next to it in a panel,
//   or `inline`, under it. The panel follows the button in the page, so Tab goes from one to the other.
import { createContext, forwardRef, useContext, useEffect, useId, useRef, useState } from "react";
import classNames from "classnames";
import { Classes, Icon, PopoverNext, Text } from "@blueprintjs/core";

// Inside a panel, entries keep Blueprint's menu look; in the sidebar itself, they get its own (`qa-sider-item`)
const NavPanelContext = createContext(false);
export const useInNavPanel = () => useContext(NavPanelContext);

export const sider_item_class = 'qa-sider-item';

export const NavList = ({ className, children, ...props }) =>
  <ul className={classNames(Classes.LIST_UNSTYLED, 'qa-nav-list', className)} {...props}>{children}</ul>;

// The props of Blueprint's MenuItem that aren't HTML attributes (integrations come from qaboard.yaml, written for
// MenuItem): dropped
const menu_item_only = ['popoverProps', 'roleStructure', 'selected', 'submenuProps', 'tagName', 'children', 'divider'];

export const NavLink = forwardRef(function NavLink(props, ref) {
  const {
    href, icon, text, label, labelElement, labelClassName, intent, active = false, disabled = false, multiline = false,
    className, textClassName, htmlTitle, shouldDismissPopover = true, after, ...rest
  } = props;
  const in_panel = useInNavPanel();
  const html = Object.fromEntries(Object.entries(rest).filter(([key]) => !menu_item_only.includes(key)));
  const is_link = !!href && !disabled;
  // without a page nor an action (the page you're on, a disabled entry): text
  const is_button = !is_link && !disabled && !!rest.onClick;
  const Tag = is_link ? 'a' : is_button ? 'button' : 'div';
  return <Tag
    ref={ref}
    {...(is_link ? { href } : is_button ? { type: 'button' } : { 'aria-disabled': disabled || undefined })}
    aria-current={active ? 'page' : undefined}
    {...html}
    className={classNames(Classes.MENU_ITEM, Classes.intentClass(intent), {
      [Classes.ACTIVE]: active,
      [Classes.DISABLED]: disabled,
      [Classes.POPOVER_DISMISS]: shouldDismissPopover && !disabled,
      'qa-nav-button': is_button,
      [sider_item_class]: !in_panel,
    }, className)}
  >
    {icon != null && <span className={Classes.MENU_ITEM_ICON} aria-hidden><Icon icon={icon} tabIndex={-1}/></span>}
    <Text className={classNames(Classes.FILL, textClassName)} ellipsize={!multiline} title={htmlTitle}>{text}</Text>
    {(label != null || labelElement != null) && <span className={classNames(Classes.MENU_ITEM_LABEL, labelClassName)}>{label}{labelElement}</span>}
    {after}
  </Tag>;
});

// A NavLink in its list item
export const NavItem = props => <li><NavLink {...props}/></li>;

export const NavDivider = ({ title }) => title
  ? <li className={Classes.MENU_HEADER}><h6 className={Classes.HEADING}>{title}</h6></li>
  : <li className={Classes.MENU_DIVIDER} aria-hidden/>;

const not_wrapped = row => row;

/**
 * An entry with pages under it.
 * - link: a NavLink to the entry's own page (Code, Admin...): the button is then a caret next to it, named
 *   `toggleLabel`. Without, the whole entry is the button (Integrations, Milestones, the collapsed sidebar's icons).
 * - icon, text, label, labelElement, intent, active: the entry, when it's the button
 * - content: what it shows (a NavPanelList, or anything); inline: under the entry, else in a panel on its right
 * - isOpen, onOpenChange: to open it from elsewhere (Milestones' favorite groups); onOpening, onClosed: the panel's
 * - wrap(row, open): wraps the entry, not its panel (the sidebar's hints)
 * - other props: the entry's button's, when it's the button
 */
export const NavDisclosure = ({ link, toggleLabel, icon, text, label, labelElement, intent, active, title, content, inline = false, isOpen, onOpenChange, onOpening, onClosed, wrap = not_wrapped, panelClassName, className, ...props }) => {
  const [own_open, setOwnOpen] = useState(false);
  const open = isOpen ?? own_open;
  const setOpen = next => {
    if (isOpen === undefined) setOwnOpen(next);
    onOpenChange?.(next);
  };
  const id = useId();
  const item = useRef(null);
  const toggle = useRef(null);
  const setOpenRef = useRef(setOpen);
  useEffect(() => { setOpenRef.current = setOpen; });
  const caret = inline ? (open ? 'chevron-down' : 'chevron-right') : 'caret-right';
  const toggle_props = {
    'aria-expanded': open,
    'aria-controls': open ? id : undefined,
    onClick: () => setOpen(!open),
    onKeyDown: event => {
      if (event.key === 'Escape' && open) {
        event.stopPropagation();
        setOpen(false);
      }
    },
  };
  const row = link
    ? <div className="qa-nav-row">
        {link}
        <button
          ref={toggle}
          type="button"
          className={classNames('qa-nav-toggle', { [Classes.ACTIVE]: open })}
          aria-label={toggleLabel}
          title={toggleLabel}
          {...toggle_props}
        >
          <Icon icon={caret} size={inline ? 12 : 16} className={Classes.MENU_SUBMENU_ICON}/>
        </button>
      </div>
    : <NavLink
        ref={toggle}
        icon={icon}
        text={text}
        label={label}
        labelElement={labelElement}
        intent={intent}
        active={active}
        title={title}
        className={classNames({ [Classes.POPOVER_OPEN]: open && !inline })}
        after={<Icon icon={caret} size={inline ? 12 : 16} className={classNames(Classes.MENU_SUBMENU_ICON, 'qa-nav-caret')} aria-hidden/>}
        {...props}
        {...toggle_props}
        shouldDismissPopover={false}
      />;

  // Tabbing out of the entry and its panel closes it. Escape in the panel closes it, back to the button
  useEffect(() => {
    const element = item.current;
    if (!open || inline || !element) return;
    const onFocusOut = event => {
      if (event.relatedTarget && !element.contains(event.relatedTarget)) setOpenRef.current(false);
    };
    const onKeyDown = event => {
      if (event.key !== 'Escape' || event.defaultPrevented || !event.target.closest?.('.qa-nav-panel')) return;
      event.preventDefault();
      event.stopPropagation();
      toggle.current?.focus();
      setOpenRef.current(false);
    };
    element.addEventListener('focusout', onFocusOut);
    element.addEventListener('keydown', onKeyDown);
    return () => {
      element.removeEventListener('focusout', onFocusOut);
      element.removeEventListener('keydown', onKeyDown);
    };
  }, [open, inline]);

  if (inline)
    return <li className={classNames('qa-nav-disclosure', className)}>
      {wrap(row, open)}
      <div id={id} hidden={!open} className="qa-nav-inline">{open && content}</div>
    </li>;

  return <li ref={item} className={classNames('qa-nav-disclosure', className)}>
    <PopoverNext
      isOpen={open}
      onInteraction={next => { if (!next) setOpen(false); }}
      placement="right-start"
      // in the page, after the button, so that Tab goes into it. `fixed`: the sidebar scrolls, it would cut it off
      usePortal={false}
      positioningStrategy="fixed"
      arrow={false}
      animation="minimal"
      autoFocus={false}
      enforceFocus={false}
      // the effect above closes it on Escape, and returns to the button
      canEscapeKeyClose={false}
      shouldReturnFocusOnClose={false}
      popoverClassName={classNames('qa-nav-popover', panelClassName)}
      onOpening={onOpening}
      onClosed={onClosed}
      content={<NavPanelContext.Provider value={true}><div id={id} className="qa-nav-panel">{content}</div></NavPanelContext.Provider>}
      renderTarget={({ ref }) => <div ref={ref} className="qa-nav-target">{wrap(row, open)}</div>}
    />
  </li>;
};

// The pages in a panel: Blueprint's menu look, a plain list
export const NavPanelList = ({ className, children, ...props }) =>
  <ul className={classNames(Classes.MENU, 'qa-nav-list', className)} {...props}>{children}</ul>;
