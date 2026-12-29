// Run cards as wide as the page, or as wide as qaboard.yaml sets them (outputs.style.width): a button above the cards,
// like a video player's theater mode. One choice for all the cards of a project, remembered in the browser: one card
// wider than the others would sit on a row of its own and move the cards after it.
import { Button, Tooltip } from "@blueprintjs/core";

import { usePrefsStore, useCardsFullWidth } from "../stores/prefs";

// The card at the top of the window, below the commit's header (`top`, in pixels), and where it is
const card_in_view = top => {
  const cards = document.querySelectorAll('.output-card[data-output-id]');
  for (const card of cards) {
    const rect = card.getBoundingClientRect();
    if (rect.bottom > top) return { card, top: rect.top };
  }
  return null;
};

// keeps that card where it was, once the cards have their new width: people stay on the run they were looking at
const keep_in_view = anchor => {
  if (!anchor) return;
  const restore = () => {
    if (!anchor.card.isConnected) return;
    const moved = anchor.card.getBoundingClientRect().top - anchor.top;
    if (Math.abs(moved) > 1) window.scrollBy({ top: moved, behavior: 'instant' });
  };
  // after React's render, then once more after the viewers resize to the new width
  requestAnimationFrame(() => requestAnimationFrame(restore));
  setTimeout(restore, 300);
};

const CardWidthButton = ({ project, width, top = 0 }) => {
  const full_width = useCardsFullWidth(project);
  const setCardsFullWidth = usePrefsStore(state => state.setCardsFullWidth);
  const toggle = () => {
    const anchor = card_in_view(top);
    setCardsFullWidth(project, !full_width);
    keep_in_view(anchor);
  };
  const label = full_width ? `Cards at most ${width} wide` : 'Cards as wide as the page';
  return <Tooltip
    content={full_width
      ? <span>Cards at most {width} wide, side by side when they fit (<code>outputs.style.width</code>)</span>
      : <span>Cards as wide as the page, rather than {width} (<code>outputs.style.width</code>)</span>}
    placement="bottom-end"
  >
    <Button
      icon={full_width ? 'minimize' : 'maximize'}
      variant="minimal"
      active={full_width}
      aria-label={label}
      aria-pressed={full_width}
      onClick={toggle}
      data-testid="card-width-button"
    />
  </Tooltip>;
};

export { CardWidthButton, card_in_view, keep_in_view };
