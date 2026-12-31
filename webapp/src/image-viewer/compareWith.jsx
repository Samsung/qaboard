// What the image is compared with: the reference, or another image the app offers (`compareWith`), e.g. another file
// of the same run: the ground truth, the input, a previous stage... The app lists them, the viewer lets users pick one.
//   compareWith: [{ id, image, label?, source?, group?, detail?, title?, unavailable?, loading? }]
// `source`: whose image it is, { id, label, color?, textColor? }, e.g. the new run or the reference: its tag says it
// (compareTag), and with images of several sources the menu asks whose to list ("Files of").
// `unavailable`: listed, with its detail that says why, but it can't be picked (e.g. an input the server can't read).
// `loading`: unavailable because the app is still looking for it.
// The video viewer shows the same menu (`noun`: 'video').
// Apps can also say where a pick applies (compareScopes), e.g. to every run of a page or to this one only.
// The viewer knows nothing of where they come from: apps add their own groups (e.g. "Suggested", "This run", later
// "Other runs").
import { useEffect, useRef, useState } from 'react';

import { normalizeImage, thumbnailUrl } from './sources';
import { Icon, Segmented } from './ui';

// The most items listed at once: type to find the others
const LIMIT = 200;

export const candidateLabel = candidate => candidate.label ?? normalizeImage(candidate.image)?.label ?? candidate.id;
// What to call it out of the menu: with whose it is, e.g. "new · stages/denoise.png"
export const compareTag = candidate => candidate.source ? `${candidate.source.label} · ${candidateLabel(candidate)}` : candidateLabel(candidate);
// The image picked, as the viewers show it: its name says whose it is, and which file
export const pickedImage = (candidate, image = candidate.image) => ({
  ...normalizeImage(image),
  label: compareTag(candidate),
  ...(candidate.source ? { source: candidate.source, name: candidateLabel(candidate) } : {}),
});

// An image's name, on the image: whose it is, then which file. `files`: the images shown aren't all the same file, so
// each says its own (its `name`).
export const ImageName = ({ image, name, files = false }) => image?.source
  ? <><span className="qiv-label-source" style={{ background: image.source.color, color: image.source.textColor }}>{image.source.label}</span>{' '}<span className="qiv-label-text">{image.name}</span></>
  : files && image?.name ? <span className="qiv-label-text">{name} · {image.name}</span>
  : name;

// The candidates whose label, group or detail have all the words of the query, in any order and case
export const matchCandidates = (candidates, query) => {
  const words = query.toLowerCase().split(/\s+/).filter(Boolean);
  if (words.length === 0) return candidates;
  return candidates.filter(candidate => {
    const text = [candidateLabel(candidate), candidate.source?.label, candidate.group, candidate.detail].filter(Boolean).join(' ').toLowerCase();
    return words.every(word => text.includes(word));
  });
};

// [{ group, items }], in the order the groups first appear
export const groupCandidates = candidates => {
  const groups = new Map();
  for (const candidate of candidates) {
    const group = candidate.group ?? null;
    if (!groups.has(group)) groups.set(group, []);
    groups.get(group).push(candidate);
  }
  return [...groups].map(([group, items]) => ({ group, items }));
};

// A path's folder, muted, and its name
const PathLabel = ({ text, query }) => {
  const slash = text.lastIndexOf('/');
  return <span className="qiv-compare-name">
    {slash > 0 && <span className="qiv-muted">{text.slice(0, slash + 1)}</span>}
    <Highlight text={text.slice(slash + 1)} query={query} />
  </span>;
};

// The first word of the query, in bold
const Highlight = ({ text, query }) => {
  const word = query.trim().toLowerCase().split(/\s+/)[0];
  const at = word ? text.toLowerCase().indexOf(word) : -1;
  if (at === -1) return text;
  return <>{text.slice(0, at)}<mark>{text.slice(at, at + word.length)}</mark>{text.slice(at + word.length)}</>;
};

// "an image", "a video"
const an = noun => `${/^[aeiou]/i.test(noun) ? 'an' : 'a'} ${noun}`;

const Thumbnail = ({ image, icon = 'media' }) => {
  const [failed, setFailed] = useState(false);
  const url = thumbnailUrl(image, null, 32);
  return <span className="qiv-compare-thumbnail">
    {url && !failed ? <img src={url} alt="" loading="lazy" onError={() => setFailed(true)} /> : <Icon icon={icon} size={14} />}
  </span>;
};

// What the image picked is, when there's a reference too (comparedAs):
// - 'image': the other image, in the reference's place
// - 'beside': one more image, next to the image and its reference. With more than two images, it's always so: a pick
//   replaces none of them.
// - 'target': what the image and its reference are both compared with, e.g. the input they come from, or a ground
//   truth. The difference then shows how far each is from it, and which is further.
export const COMPARED_AS = [
  { value: 'image', label: 'Instead of it', title: 'The image picked takes its place' },
  { value: 'beside', label: 'Next to it', title: 'All three show: the image, its reference and the image picked' },
  { value: 'target', label: 'As the target of both', title: 'Both are compared with the image picked, e.g. their input or a ground truth: Difference shows how far each is from it, and which is further' },
];
export const normalizeComparedAs = value => COMPARED_AS.some(option => option.value === value) ? value : 'image';
// ...with more than two images
export const COMPARED_AS_SEVERAL = [
  { value: 'beside', label: 'Next to them', title: 'The image picked gets its own tile: the others stay' },
  { value: 'target', label: 'As the target of all', title: 'All are compared with the image picked, e.g. their input or a ground truth: Difference shows how far each is from it' },
];

// Whose images the candidates are, in order: [{ id, label, color?, textColor? }]
export const candidateSources = candidates => [...new Map(candidates.filter(c => c.source).map(c => [c.source.id, c.source])).values()];

// What the menu picks to show the image alone, without its reference (imageAlone: its name, when it's offered)
export const IMAGE_ALONE = ' the image alone';

// The menu: a search box, whose files to list, the reference, then the app's images by group. Arrows and Enter pick one.
// several: with more than two images, their names. The first line then shows them only, without another image.
export const CompareWithMenu = ({ reference, imageAlone = null, referenceName, theReference = 'the reference', several = null, candidates, selected, onSelect, close, scopes = [], scope, onScopeChange, noun = 'image', as, onAsChange, added = null, onToggleAdded, cantAdd = null }) => {
  const [query, setQuery] = useState('');
  // Whose files are listed. Searching finds everyone's, these first.
  const sources = candidateSources(candidates);
  const picked = candidates.find(candidate => candidate.id === selected);
  const [source_setting, setSource] = useState(picked?.source?.id);
  const source = sources.find(({ id }) => id === source_setting)?.id ?? sources[0]?.id;
  const of_source = candidates.filter(candidate => !candidate.source || candidate.source.id === source);
  const matches = query.trim() ? matchCandidates([...of_source, ...candidates.filter(candidate => !of_source.includes(candidate))], query) : of_source;
  const pickSource = id => {
    setSource(id);
    setActive(0);
    // the same file, of the other run: what people switch for
    const twin = picked?.source && candidates.find(c => c.source?.id === id && !c.unavailable && candidateLabel(c) === candidateLabel(picked));
    if (twin && twin.id !== selected) onSelect(twin.id);
  };
  const same_file = normalizeImage(reference)?.name;
  // added: the ids of the images added next to the others, with the + of each: the one picked is then never one more
  const roles = several ? COMPARED_AS_SEVERAL : added ? COMPARED_AS.filter(option => option.value !== 'beside') : COMPARED_AS;
  const role = roles.find(option => option.value === normalizeComparedAs(as)) ?? roles[0];
  const shown = matches.slice(0, LIMIT);
  const groups = groupCandidates(shown);
  // what Enter picks: the reference (null) when it's listed, then the images
  const show_reference = !!reference && matchCandidates([{ label: `${several ? several.join(' ') : referenceName} reference ${same_file ?? ''}` }], query).length > 0;
  const show_alone = !!imageAlone && matchCandidates([{ label: `Only ${imageAlone} alone` }], query).length > 0;
  const order = [...(show_reference ? [null] : []), ...(show_alone ? [IMAGE_ALONE] : []), ...groups.flatMap(({ items }) => items.filter(item => !item.unavailable).map(item => item.id))];
  const [active, setActive] = useState(() => Math.max(0, order.indexOf(selected ?? null)));
  const active_id = order[Math.min(active, order.length - 1)];
  const list = useRef(null);
  useEffect(() => {
    list.current?.querySelector('[data-active="true"]')?.scrollIntoView?.({ block: 'nearest' });
  }, [active_id]);
  const pick = id => {
    onSelect(id);
    close();
  };
  const onKeyDown = event => {
    const step = { ArrowDown: 1, ArrowUp: -1 }[event.key];
    if (step && order.length > 0) {
      event.preventDefault();
      setActive((Math.min(active, order.length - 1) + step + order.length) % order.length);
    } else if (event.key === 'Enter' && order.length > 0) {
      event.preventDefault();
      pick(active_id);
    }
  };
  const item = (id, content, props) => <button
    key={id ?? 'reference'}
    type="button"
    role="option"
    aria-selected={id === (selected ?? null)}
    data-active={id === active_id}
    className={`qiv-compare-item ${id === (selected ?? null) ? 'qiv-active' : ''}`}
    onClick={() => pick(id)}
    onPointerMove={() => setActive(order.indexOf(id))}
    {...props}
  >
    {content}
    <Icon icon="tick" size={14} className={id === (selected ?? null) ? '' : 'qiv-hidden'} />
  </button>;

  // its + adds it next to the others. The menu stays open, to add another
  const withAdd = (candidate, option) => {
    if (!added || candidate.id === selected) return option;
    const is_added = added.includes(candidate.id);
    const action = is_added ? 'Remove it from the images shown' : cantAdd ?? 'Add it next to the images shown';
    return <div key={candidate.id} className="qiv-compare-addable" data-added={is_added || undefined}>
      {option}
      <button type="button" className="qiv-compare-add" title={action} aria-label={`${is_added ? 'Remove' : 'Add'} ${compareTag(candidate)}`} aria-pressed={is_added} disabled={!is_added && !!cantAdd} onClick={() => onToggleAdded(candidate.id)}>
        <Icon icon={is_added ? 'tick' : 'plus'} size={14} />
      </button>
    </div>;
  };

  return <div className="qiv-compare-menu">
    <label className="qiv-compare-search">
      <Icon icon="search" size={14} />
      <input
        // oxlint-disable-next-line jsx-a11y/no-autofocus -- the menu opened to find an image
        autoFocus
        type="search"
        placeholder={`Find ${an(noun)}…`}
        aria-label={`Find ${an(noun)} to compare with`}
        value={query}
        onChange={event => { setQuery(event.target.value); setActive(0); }}
        onKeyDown={onKeyDown}
      />
    </label>
    {sources.length > 1 && <div className="qiv-compare-sources">
      <span className="qiv-muted">Files of</span>
      <Segmented
        label={`Whose ${noun}s to list`}
        options={sources.map(({ id, label, color }) => ({
          value: id,
          label: <><span className="qiv-compare-dot" style={{ background: color }} />{label}</>,
          title: `List the files of ${label}. When it has the file picked too, compare with that one`,
        }))}
        value={source}
        onChange={pickSource}
      />
    </div>}
    <div className="qiv-compare-list" role="listbox" aria-label="Compare with" ref={list}>
      {show_reference && item(null, <>
        <span className="qiv-compare-thumbnail qiv-compare-reference"><Icon icon="comparison" size={14} /></span>
        <span className="qiv-compare-text">
          <span className="qiv-compare-name">{several ? `No other ${noun}` : referenceName}{!several && same_file && <span className="qiv-muted"> · {same_file}</span>}</span>
          <span className="qiv-compare-detail">{several ? `The same file of each: ${several.join(', ')}` : normalizeImage(reference)?.detail ?? 'The reference'}</span>
        </span>
      </>, { title: several ? `Show the same file of ${several.join(', ')} only` : `Compare with ${theReference}` })}
      {show_alone && item(IMAGE_ALONE, <>
        <span className="qiv-compare-thumbnail"><Icon icon="media" size={14} /></span>
        <span className="qiv-compare-text">
          <span className="qiv-compare-name">Only {imageAlone}</span>
          <span className="qiv-compare-detail">Without {theReference}</span>
        </span>
      </>, { title: `Show ${imageAlone} alone, without ${theReference}` })}
      {groups.map(({ group, items }) => <div key={group ?? ''} role="group" aria-label={group ?? undefined}>
        {group && <div className="qiv-menu-title">{group}</div>}
        {items.map(candidate => candidate.unavailable
          ? <div key={candidate.id} className="qiv-compare-item qiv-compare-unavailable" role="option" aria-selected={false} aria-disabled="true" title={candidate.title ?? candidate.detail}>
            <span className="qiv-compare-thumbnail"><Icon icon="offline" size={14} /></span>
            <span className="qiv-compare-text">
              <PathLabel text={candidateLabel(candidate)} query={query} />
              {candidate.detail && <span className="qiv-compare-detail">{candidate.detail}</span>}
            </span>
          </div>
          : withAdd(candidate, item(candidate.id, <>
          <Thumbnail image={candidate.image} icon={noun === 'video' ? 'video' : 'media'} />
          <span className="qiv-compare-text">
            <PathLabel text={candidateLabel(candidate)} query={query} />
            {candidate.detail && <span className="qiv-compare-detail">{candidate.detail}</span>}
          </span>
        </>, { title: candidate.title ?? compareTag(candidate) })))}
      </div>)}
      {order.length === 0 && !shown.some(candidate => candidate.unavailable) && <div className="qiv-hint">
        {candidates.length === 0 ? `No other ${noun} to compare with` : <>No {noun} matches “{query}”</>}
      </div>}
      {matches.length > shown.length && <div className="qiv-hint">{matches.length - shown.length} more: type to find them</div>}
    </div>
    {scopes.length > 1 && <div className="qiv-compare-scope">
      <span className="qiv-muted">Apply to</span>
      <Segmented label="Apply to" options={scopes} value={scope} onChange={onScopeChange} />
      <span className="qiv-compare-scope-hint">{scopes.find(option => option.value === scope)?.title}</span>
    </div>}
    {onAsChange && reference && <div className="qiv-compare-scope">
      <span className="qiv-muted">With {several ? 'the others' : referenceName}</span>
      <Segmented label={`What the ${noun} picked is, with ${several ? 'the others' : theReference}`} options={roles} value={role.value} onChange={onAsChange} />
      <span className="qiv-compare-scope-hint">{role.title}</span>
    </div>}
    <div className="qiv-hint qiv-compare-footer">
      {added && <>Click an image to compare with it, <b>+</b> to add it next to the others<br /></>}
      <kbd>↑</kbd> <kbd>↓</kbd> <kbd>Enter</kbd> to pick · <kbd>c</kbd> {several ? `hides or shows the ${noun} picked last` : `switches between ${theReference} and the ${noun} picked last`}
    </div>
  </div>;
};
