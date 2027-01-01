// A viewer of the web app, live in the page, on made-up data and without a server: <Playground id="flame-graphs" />.
// The viewers are the playgrounds of their development, built by `npm run build:playground` in webapp/ (see
// webapp/vite.playground.config.js) and served under <baseUrl>playground/. What each shows is in playgrounds.json.
// - Until the reader clicks, it's a picture: a viewer zooms with the wheel, it would stop the page's scroll.
// - Readers can open their own files: the browser gives them to the viewer as blob: URLs, nothing is sent.
// - Without the build (a checkout without webapp/build-playground, a server's own docs), it shows its children, the
//   section's <Shot> or <Clip>, and links to the public site.
import React, {useEffect, useRef, useState, type ReactNode} from 'react';
import clsx from 'clsx';
import Link from '@docusaurus/Link';
import useBaseUrl from '@docusaurus/useBaseUrl';
import useDocusaurusContext from '@docusaurus/useDocusaurusContext';
import {useColorMode} from '@docusaurus/theme-common';
import playgrounds from './playgrounds.json';
import styles from './styles.module.css';

export type PlaygroundInfo = {
  id: string;
  /** The page of webapp/, without .html */
  page: string;
  /** Its options: the comment at the top of its playground.jsx */
  query: string;
  /** CSS px */
  height: number;
  title: string;
  /** What the made-up data shows */
  what: string;
  /** One thing to do first */
  tryThis: string;
  /** It reads the reader's own files */
  files?: {accept: string; formats: string};
};
export const PLAYGROUNDS = playgrounds as PlaygroundInfo[];

const PUBLIC_PAGE = 'https://samsung.github.io/qaboard/docs/get-started/playground/';

type Files = {new?: File; ref?: File};

/** The viewer's address for these files. The blob: URLs live as long as the page: a few files the reader picked */
function queryOf({query, files: reads}: PlaygroundInfo, files: Files | null, dark: boolean) {
  const params = new URLSearchParams(query);
  if (reads && files?.new) {
    params.set('new', URL.createObjectURL(files.new));
    params.set('name', files.new.name);
    params.set('new_label', files.ref ? files.new.name : 'your file');
    if (files.ref) {
      params.set('ref', URL.createObjectURL(files.ref));
      params.set('ref_label', files.ref.name);
    }
  }
  if (dark)
    params.set('dark', '');
  return params.toString();
}

function FileButton({label, accept, file, onPick}: {label: string; accept: string; file?: File; onPick: (file: File) => void}) {
  return (
    <label className={styles.fileButton}>
      <input
        type="file"
        accept={accept || undefined}
        onChange={event => {
          const picked = event.target.files?.[0];
          if (picked)
            onPick(picked);
        }}
      />
      <span>{file ? `${label}: ${file.name}` : label}</span>
    </label>
  );
}

function Viewer({playground, intro}: {playground: PlaygroundInfo; intro: boolean}) {
  const {colorMode} = useColorMode();
  const base = useBaseUrl(`/playground/${playground.page}.html`);
  const frame = useRef<HTMLDivElement>(null);
  const iframe = useRef<HTMLIFrameElement>(null);
  const [near, setNear] = useState(false);
  const [active, setActive] = useState(false);
  const [files, setFiles] = useState<Files | null>(null);
  const [src, setSrc] = useState<string | null>(null);

  // Loads (about 1 MB) when it gets close to the window, not with the page
  useEffect(() => {
    const observer = new IntersectionObserver(entries => entries.some(e => e.isIntersecting) && setNear(true), {rootMargin: '200px'});
    if (frame.current)
      observer.observe(frame.current);
    return () => observer.disconnect();
  }, []);
  useEffect(() => {
    if (near)
      setSrc(`${base}?${queryOf(playground, files, colorMode === 'dark')}`);
  }, [near, base, playground, files, colorMode]);

  const pick = (side: keyof Files) => (file: File) => {
    setFiles(current => ({...current, [side]: file}));
    setActive(true);
  };
  const start = () => {
    setActive(true);
    iframe.current?.focus();
  };
  return (
    <div className={styles.playground} data-nosearch="">
      {intro && (
        <div className={styles.intro}>
          <p className={styles.what}>{files?.new ? 'Your files. They stay in your browser.' : playground.what}</p>
          {!files?.new && <p className={styles.tryThis}>{playground.tryThis}</p>}
        </div>
      )}
      <div ref={frame} className={clsx(styles.frame, active && styles.active)} style={{height: playground.height}}>
        {src && (
          <iframe
            ref={iframe}
            key={src}
            src={src}
            title={`${playground.title}: the viewer, on made-up data`}
            // inert: until it's started, the keyboard skips it
            inert={!active}
            allow="fullscreen; clipboard-write"
          />
        )}
        {!active && (
          <button type="button" className={styles.start} onClick={start}>
            <span>
              <svg viewBox="0 0 16 16" width="14" height="14" aria-hidden="true">
                <path d="M4 2.5v11l9-5.5z" fill="currentColor" />
              </svg>
              Try it
            </span>
          </button>
        )}
      </div>
      <div className={styles.footer}>
        {playground.files && (
          <span className={styles.files} role="group" aria-label="Open your own files">
            <span>Open yours, {playground.files.formats}:</span>
            <FileButton label="New" accept={playground.files.accept} file={files?.new} onPick={pick('new')} />
            {files?.new && <FileButton label="Reference" accept={playground.files.accept} file={files.ref} onPick={pick('ref')} />}
            {files?.new && (
              <button type="button" className={styles.link} onClick={() => setFiles(null)}>
                Back to the example
              </button>
            )}
          </span>
        )}
        {/* _blank: a page of its own, not a page of the docs */}
        <a className={styles.fullPage} href={src ?? `${base}?${playground.query}`} target="_blank" rel="noopener">
          Full page
        </a>
      </div>
    </div>
  );
}

function find(id: string): PlaygroundInfo {
  const playground = PLAYGROUNDS.find(p => p.id === id);
  if (!playground)
    throw new Error(`<Playground id="${id}">: use one of ${PLAYGROUNDS.map(p => p.id).join(', ')} (src/components/Playground/playgrounds.json)`);
  return playground;
}

function useHasPlaygrounds() {
  return !!useDocusaurusContext().siteConfig.customFields?.has_playgrounds;
}

function Elsewhere({id, children}: {id?: string; children: ReactNode}) {
  return (
    <p className={styles.elsewhere} data-nosearch="">
      <Link to={id ? `${PUBLIC_PAGE}?viewer=${id}` : PUBLIC_PAGE}>{children}</Link>
    </p>
  );
}

export default function Playground({id, intro = true, children}: {id: string; intro?: boolean; children?: ReactNode}) {
  const playground = find(id);
  if (!useHasPlaygrounds())
    return (
      <>
        {children}
        <Elsewhere id={id}>Try this viewer in your browser, on the public docs</Elsewhere>
      </>
    );
  return <Viewer playground={playground} intro={intro} />;
}

/** Every viewer, one at a time: the page "Try the viewers". ?viewer=<id> opens one of them. */
export function PlaygroundGallery() {
  const [id, setId] = useState(PLAYGROUNDS[0].id);
  useEffect(() => {
    const asked = new URLSearchParams(window.location.search).get('viewer');
    if (PLAYGROUNDS.some(p => p.id === asked))
      setId(asked!);
  }, []);
  if (!useHasPlaygrounds())
    return <Elsewhere>Try the viewers in your browser, on the public docs</Elsewhere>;
  const choose = (chosen: string) => {
    setId(chosen);
    window.history.replaceState(window.history.state, '', `?viewer=${chosen}${window.location.hash}`);
  };
  return (
    <>
      <div className={styles.choices} role="group" aria-label="Viewers">
        {PLAYGROUNDS.map(p => (
          <button key={p.id} type="button" aria-pressed={p.id === id} onClick={() => choose(p.id)}>
            {p.title}
          </button>
        ))}
      </div>
      <Viewer key={id} playground={find(id)} intro />
    </>
  );
}
