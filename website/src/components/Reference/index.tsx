// What the generated reference pages are made of (plugins/reference): a key of a file, an option of a command, a
// parameter of an endpoint. In MDX, without an import.
import React, {useEffect, useRef, type ReactNode} from 'react';
import clsx from 'clsx';
import Link from '@docusaurus/Link';
import useBrokenLinks from '@docusaurus/useBrokenLinks';
import {useAnchorTargetClassName} from '@docusaurus/theme-common';
import styles from './styles.module.css';

export type PropProps = {
  name: string;
  /** Its whole path, when the name is only the end of it: what people search */
  full?: string;
  id?: string;
  type?: string;
  required?: boolean;
  repeat?: boolean;
  default?: string;
  deprecated?: boolean;
  /** path, query, header */
  where?: string;
  /** The environment variable that sets it */
  env?: string;
  children?: ReactNode;
};

export function Prop({name, full, id, type, required, repeat, default: value, deprecated, where, env, children}: PropProps) {
  const brokenLinks = useBrokenLinks();
  const target = useAnchorTargetClassName(id);
  if (id)
    brokenLinks.collectAnchor(id);
  return (
    <div className={clsx(styles.prop, target)} id={id} data-prop="">
      <div className={styles.head}>
        <code className={clsx(styles.name, deprecated && styles.old)} title={full}>
          {name}
        </code>
        {type && <span className={styles.type}>{type}</span>}
        {where && where !== 'query' && <span className={styles.type}>in the {where}</span>}
        {required && <span className={styles.required}>required</span>}
        {repeat && <span className={styles.type}>repeatable</span>}
        {deprecated && <span className={styles.deprecated}>deprecated</span>}
        {value !== undefined && (
          <span className={styles.type}>
            default: <code>{value}</code>
          </span>
        )}
        {env && (
          <span className={styles.type}>
            or <code>${env}</code>
          </span>
        )}
        {id && (
          <Link to={`#${id}`} className={clsx('hash-link', styles.hash)} aria-label={`Link to ${full ?? name}`}>
            &#8203;
          </Link>
        )}
      </div>
      {children && <div className={styles.about}>{children}</div>}
    </div>
  );
}

/** Under a heading: what the value is */
export function Facts({type, deprecated}: {type?: string; deprecated?: boolean}) {
  return (
    <p className={styles.facts}>
      {type && <span className={styles.type}>{type}</span>}
      {deprecated && <span className={styles.deprecated}>deprecated</span>}
    </p>
  );
}

/** Details that are open when the address points inside them */
export function Fold({summary, children}: {summary: string; children: ReactNode}) {
  const ref = useRef<HTMLDetailsElement>(null);
  useEffect(() => {
    const reveal = () => {
      const target = window.location.hash && document.getElementById(decodeURIComponent(window.location.hash.slice(1)));
      if (target && target !== ref.current && ref.current?.contains(target) && !ref.current.open) {
        ref.current.open = true;
        target.scrollIntoView();
      }
    };
    reveal();
    window.addEventListener('hashchange', reveal);
    return () => window.removeEventListener('hashchange', reveal);
  }, []);
  return (
    <details ref={ref} className={styles.fold}>
      <summary>{summary}</summary>
      <div>{children}</div>
    </details>
  );
}

export function Group({title, children}: {title: string; children: ReactNode}) {
  return (
    <div className={styles.group}>
      <p className={styles.groupTitle}>{title}</p>
      {children}
    </div>
  );
}

function Method({method}: {method: string}) {
  return <span className={clsx(styles.method, styles[method.toLowerCase()])}>{method}</span>;
}

export function Endpoint({method, path}: {method: string; path: string}) {
  return (
    <p className={styles.endpoint}>
      <Method method={method} /> <code>{path}</code>
    </p>
  );
}

export function EndpointLink({method, path, to, summary}: {method: string; path: string; to: string; summary: string}) {
  return (
    <p className={styles.row}>
      <Method method={method} />
      <Link to={to}>
        <code>{path}</code>
      </Link>
      <span>{summary}</span>
    </p>
  );
}
