// What users copy, save and open: each image, each difference, and everything that shows, as one picture.
// With two images, a line per action. With more, it would be a long list: a row per image, with its buttons.
import { useSyncExternalStore } from 'react';

import { Button, Icon, MenuDivider, MenuItem } from './ui';
import { canvasBlob, drawPicture } from './viewPicture';

// What to tell users once something was copied or saved, or not
export const copied = (copy, what) => copy().then(() => `Copied the ${what}`, error => `Can't copy the ${what}: ${error.message}`);

// draw: () => a canvas. Drawn at once: it's what shows when users click, and browsers only let us copy then
const copyPicture = async draw => {
  if (!navigator.clipboard?.write || typeof ClipboardItem === 'undefined')
    throw new Error("your browser can't copy images here (it needs https)");
  await navigator.clipboard.write([new ClipboardItem({ 'image/png': canvasBlob(draw()) })]);
};
const savePicture = async (draw, filename) => {
  const url = URL.createObjectURL(await canvasBlob(draw()));
  const link = document.createElement('a');
  link.href = url;
  link.download = filename;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
};

const never = () => () => {};
// Whether a pane of a viewer has its image
const useReady = (controller, pane) => {
  const snapshot = useSyncExternalStore(controller?.subscribe ?? never, controller?.getSnapshot ?? (() => null));
  return snapshot?.[pane]?.status === 'ready';
};

const ImageItem = ({ icon, text, image, onClick }) =>
  <MenuItem icon={icon} text={text} disabled={!useReady(image.controller, image.pane)} onClick={onClick} />;

const Row = ({ entry, what, saved, onCopy, onSave, close }) => {
  const ready = useReady(entry.controller, entry.pane);
  return <div className="qiv-export-row" role="group" aria-label={entry.name}>
    <span className="qiv-swatch" style={{ background: entry.color }} />
    <span className="qiv-export-name" title={entry.name}>{entry.name}</span>
    <Button icon="duplicate" title={`Copy the ${what}`} disabled={!ready} onClick={onCopy} />
    <Button icon="download" title={`Save the ${saved} (PNG)`} disabled={!ready} onClick={onSave} />
    {entry.href && <a className="qiv-button qiv-icon-only" href={entry.href} target="_blank" rel="noopener noreferrer" title={`Open the ${entry.name} file`} aria-label={`Open the ${entry.name} file`} onClick={close}><Icon icon="media" /></a>}
  </div>;
};

// images: [{ key, name, color, controller, pane, href }], the viewer and the pane that draw each.
// differences: [{ key, name, color, controller, pane, canvas() }], those that show. all: { text, draw() }, or null when one thing shows.
// baseName: of the files saved. rows: a row per image. hint: said under the menu.
export const ExportMenu = ({ images, differences, all, filter, baseName, rows, hint, notify, close }) => {
  const copy = (draw, what) => { copied(() => copyPicture(draw), what).then(notify); close(); };
  const save = (draw, what, suffix) => {
    savePicture(draw, `${baseName}.${suffix}.png`).catch(error => notify(`Can't save the ${what}: ${error.message}`));
    close();
  };
  const imageOf = image => () => drawPicture(image.controller.canvas(image.pane), filter);
  const differenceOf = difference => () => drawPicture(difference.canvas());
  const copyImage = image => copy(imageOf(image), `${image.name} image`);
  const saveImage = image => save(imageOf(image), `${image.name} view`, image.name);
  const whatOf = difference => difference.name ? `difference ${difference.name}` : 'difference';
  const copyDifference = difference => copy(differenceOf(difference), whatOf(difference));
  const saveDifference = difference => save(differenceOf(difference), whatOf(difference), whatOf(difference));
  const copyAll = all && <MenuItem icon="duplicate" text={`Copy ${all.text}`} title="One picture of what shows, with the images' names" onClick={() => copy(all.draw, 'images')} />;
  const saveAll = all && <MenuItem icon="download" text={`Save ${all.text} (PNG)`} title="One picture of what shows, with the images' names" onClick={() => save(all.draw, 'images', 'all')} />;

  if (rows) return <div className="qiv-menu qiv-export" role="group" aria-label="Copy or save the images">
    {copyAll}
    {saveAll}
    <MenuDivider title="Each image" />
    {images.map(image => <Row key={image.key} entry={image} what={`${image.name} image`} saved={`${image.name} view`} onCopy={() => copyImage(image)} onSave={() => saveImage(image)} close={close} />)}
    {differences.length > 0 && <MenuDivider title="Each difference" />}
    {differences.map(difference => <Row key={difference.key} entry={difference} what={whatOf(difference)} saved={whatOf(difference)} onCopy={() => copyDifference(difference)} onSave={() => saveDifference(difference)} close={close} />)}
    {hint && <div className="qiv-hint">{hint}</div>}
  </div>;

  const files = images.filter(image => image.href);
  return <div className="qiv-menu" role="menu">
    {images.map(image => <ImageItem key={image.key} icon="duplicate" text={`Copy the ${image.name} image`} image={image} onClick={() => copyImage(image)} />)}
    {differences.map(difference => <MenuItem key={difference.key} icon="duplicate" text={`Copy the ${whatOf(difference)}`} onClick={() => copyDifference(difference)} />)}
    {copyAll}
    <MenuDivider />
    {images.map(image => <ImageItem key={image.key} icon="download" text={`Save the ${image.name} view (PNG)`} image={image} onClick={() => saveImage(image)} />)}
    {differences.map(difference => <MenuItem key={difference.key} icon="download" text={`Save the ${whatOf(difference)} (PNG)`} onClick={() => saveDifference(difference)} />)}
    {saveAll}
    {files.length > 0 && <MenuDivider />}
    {files.map(image => <MenuItem key={image.key} icon="media" text={`Open the ${image.name} file`} href={image.href} onClick={close} />)}
    {hint && <div className="qiv-hint">{hint}</div>}
  </div>;
};
