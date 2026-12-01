// Images of a tool result: new next to the reference's, or one in place of the other to see what changed
import { useState } from "react";

import { useLooking } from "./host";

// new, reference, new, reference...: pairs
function pairs(images) {
  const found = [];
  for (let i = 0; i < images.length; i++) {
    const a = images[i], b = images[i + 1];
    const pair = b && a.caption.startsWith("new") && b.caption.startsWith("reference");
    found.push(pair ? { new: a, reference: b, what: a.caption.replace(/^new\s*—\s*/, "") } : { new: a, what: a.caption });
    if (pair) i++;
  }
  return found;
}

const Figure = ({ image, ...props }) => <figure>
  <img src={image.src} alt={image.caption} {...props}/>
  <figcaption>{image.caption}</figcaption>
</figure>;

// In place: one image, a click swaps it with the other. Small changes jump out, like in the web app's image viewer
// ("Single", key T)
function Pair({ pair, in_place }) {
  const [side, setSide] = useState("new");
  if (!pair.reference) return <div className="qa-pair"><Figure image={pair.new}/></div>;
  if (!in_place) return <div className="qa-pair qa-pair-sides"><Figure image={pair.new}/><Figure image={pair.reference}/></div>;
  const other = side === "new" ? "reference" : "new";
  const swap = () => setSide(other);
  return <div className="qa-pair qa-pair-single">
    <figure>
      <button type="button" className="qa-swap" onClick={swap} title={`Click to show the ${other} image`}>
        <img src={pair[side].src} alt={pair[side].caption}/>
      </button>
      <figcaption>
        <span className={`qa-badge qa-side-${side}`}>Showing: {side}</span> {pair.what}
        <button type="button" className="qa-button qa-link" onClick={swap}>Show {other}</button>
      </figcaption>
    </figure>
  </div>;
}

export function Images({ images }) {
  const [in_place, setInPlace] = useState(false);
  const all = pairs(images);
  const compared = all.some(pair => pair.reference);
  useLooking(3, compared && in_place ? "new and reference images swapped in place" : "");
  return <div>
    {compared && <div className="qa-row qa-images-bar">
      <span className="qa-row qa-group" role="group" aria-label="How new and reference are shown">
        <button type="button" className="qa-button" aria-pressed={!in_place} onClick={() => setInPlace(false)}>Side by side</button>
        <button type="button" className="qa-button" aria-pressed={in_place} onClick={() => setInPlace(true)} title="One image at a time: click it to swap new and reference">Swap in place</button>
      </span>
      {in_place && <span className="qa-muted">Click an image to swap new and reference.</span>}
    </div>}
    {all.map((pair, index) => <Pair key={index} pair={pair} in_place={in_place}/>)}
  </div>;
}

export default Images;
