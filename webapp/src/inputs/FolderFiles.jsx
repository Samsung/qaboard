// A folder input (a sequence, several cameras, a slice of a test set) in the viewer: one of its files at a time, first the
// one on its tile. A slider, or , and . (like video editors), goes through the images of a folder in place: the zoom stays.
// With several folders of images (cameras, or masks and depth next to the frames), buttons switch at the same moment.
import { Suspense, lazy, useEffect, useState } from 'react';
import { Button, Classes, HTMLSelect, SegmentedControl, Spinner, Tag } from '@blueprintjs/core';

import { NonIdealState } from '../components/states';
import { is_typing } from '../components/HelpSheet';
import { file_kind, thumbnail_url } from './api';
import { folder_words, folder_of, siblings_of, image_groups, same_moment, first_shown } from './folders';
import styles from './FolderFiles.module.css';

const InputImage = lazy(() => import('./InputImage'));

const name_of = path => path.slice(path.lastIndexOf('/') + 1);

const Steps = ({ names, index, onChange, what }) => {
  useEffect(() => {
    const onKeyDown = event => {
      if (event.defaultPrevented || is_typing(event.target) || event.altKey || event.metaKey || event.ctrlKey) return;
      const step = event.key === ',' ? -1 : event.key === '.' ? 1 : 0;
      if (!step || !names[index + step]) return;
      event.preventDefault();
      onChange(index + step);
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  });
  return <div className={styles.steps}>
    <Button variant="minimal" size="small" icon="chevron-left" aria-label={`Previous ${what}`} title={`Previous ${what} (,)`} disabled={index <= 0} onClick={() => onChange(index - 1)}/>
    <input
      type="range" min={0} max={names.length - 1} value={index} aria-label={`The ${what} shown`} aria-valuetext={`${name_of(names[index])}, ${index + 1} of ${names.length}`}
      onChange={event => onChange(Number(event.currentTarget.value))}
    />
    <Button variant="minimal" size="small" icon="chevron-right" aria-label={`Next ${what}`} title={`Next ${what} (.)`} disabled={index >= names.length - 1} onClick={() => onChange(index + 1)}/>
    <span className={`${styles.count} ${Classes.TEXT_MUTED}`}>{(index + 1).toLocaleString('en')} / {names.length.toLocaleString('en')}</span>
  </div>;
};

// Frames browsers don't decode (raw): the few the server made, as on the tile
const Previews = ({ project, input, folder }) => {
  const [index, setIndex] = useState(Math.floor(folder.frames.length / 2));
  return <div className={styles.folder}>
    <div className={styles.head}>
      <strong>{folder_words(folder)}</strong>
      <span className={Classes.TEXT_MUTED}>{folder.frames.length} of them, as the server decodes them: {folder.frames[index]}</span>
    </div>
    <div className={styles.file}>
      <Suspense fallback={<Spinner size={32}/>}>
        <InputImage
          syncKey={`input-${input.id}`}
          image={{ url: `${thumbnail_url(project, input, 1024)}&frame=${index}`, label: folder.frames[index] }}
          notice={<Tag minimal icon="info-sign" title="Browsers can't decode this format: the server decoded it into a JPEG (1024 pixels at most)">preview</Tag>}
        />
      </Suspense>
    </div>
    <Steps names={folder.frames} index={index} onChange={setIndex} what="frame"/>
  </div>;
};

// `FileView`: the viewer of a file by its kind ({name, url, size, syncKey})
const FolderFiles = ({ project, input, data, FileView }) => {
  const files = data.files ?? [];
  const folder = data.folder;
  const [picked, setPicked] = useState(null);
  const shown = picked ?? first_shown(files, folder?.cover, file_kind);
  const file = files.find(file => file.name === shown) ?? files[0];
  if (!file) return folder?.kind === 'unreadable'
    ? <NonIdealState className={Classes.DARK} icon="lock" title="Folder not readable" description="The server can’t list this folder: its permissions don’t let it."/>
    : <NonIdealState className={Classes.DARK} icon="folder-open" title="An empty folder"/>;
  // nothing the browser shows but what the server decodes
  if (folder?.frames?.length > 1 && !file_kind(folder.cover) && picked === null) return <Previews project={project} input={input} folder={folder}/>;
  const siblings = siblings_of(files, file.name, file_kind);
  const index = siblings.indexOf(file);
  const groups = image_groups(files, file_kind);
  const kind = file_kind(file.name);
  const what = kind !== 'image' ? 'file' : folder?.kind === 'images' ? 'image' : 'frame';
  return <div className={styles.folder}>
    <div className={styles.head}>
      {folder && folder_words(folder) && <strong>{folder_words(folder)}</strong>}
      {groups.length > 0 && <SegmentedControl
        size="small" aria-label="Folder shown"
        value={folder_of(file.name)}
        onValueChange={value => setPicked(same_moment(files, file.name, value, file_kind))}
        options={groups.map(({ folder, label }) => ({ value: folder, label }))}
      />}
      <HTMLSelect
        aria-label="File shown"
        value={file.name}
        onChange={event => setPicked(event.currentTarget.value)}
        options={files.map(file => ({ value: file.name, label: file.name }))}
      />
      {data.files_truncated && <span className={Classes.TEXT_MUTED} title="The folder has more: these are spread over it">{files.length.toLocaleString('en')} of its files</span>}
    </div>
    <div className={styles.file}>
      {/* images change in place, the others start again */}
      <FileView key={kind === 'image' ? 'image' : file.url} name={file.name} url={file.url} size={file.size} syncKey={`input-${input.id}`}/>
    </div>
    {siblings.length > 1 && <Steps names={siblings.map(file => file.name)} index={index} onChange={i => setPicked(siblings[i].name)} what={what}/>}
  </div>;
};

export default FolderFiles;
