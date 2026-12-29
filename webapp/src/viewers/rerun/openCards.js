// Which recording viewers of the page hold memory: hundreds of MB each, and browsers allow about 16 WebGL views per page.
// A card that's off screen frees them when another one opens, or after a minute. It opens again, at the same time and
// seen from the same place, when it's back on screen.
export const createOpenCards = ({ delay = 60_000 } = {}) => {
  const cards = new Map(); // free() => { visible, timer }
  const free = card => {
    clearTimeout(cards.get(card)?.timer);
    cards.delete(card);
    card();
  };
  return {
    // `card`: the function that frees it, its key here
    opened(card) {
      for (const [other, { visible }] of cards) if (other !== card && !visible) free(other);
      if (!cards.has(card)) cards.set(card, { visible: true });
    },
    closed(card) {
      clearTimeout(cards.get(card)?.timer);
      cards.delete(card);
    },
    setVisible(card, visible) {
      const state = cards.get(card);
      if (!state) return;
      clearTimeout(state.timer);
      cards.set(card, { visible, timer: visible ? undefined : setTimeout(() => free(card), delay) });
    },
  };
};

export const openCards = createOpenCards();
