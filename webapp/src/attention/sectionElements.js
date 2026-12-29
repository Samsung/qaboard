// The sections of the runs on the page, for what goes from one to another (j, k, Shift+j...). The runs come after their
// section's header: among the cards, in one list (viewers/OutputCardsList.jsx), or in a <section> of its own (tiles, rows).

// [{ header, runs }], in the page's order: their elements. No runs in folded ones
export const shown_sections = () => {
  const sections = [];
  for (const element of document.querySelectorAll('.qa-runs-section-header, [data-run]')) {
    if (element.matches('.qa-runs-section-header')) sections.push({ header: element, runs: [] });
    else sections.at(-1)?.runs.push(element);
  }
  return sections;
};

// Where it starts in the window. The header itself sticks under the page's
export const start_of = ({ header }) => header.previousElementSibling.getBoundingClientRect().top;

export const toggle_of = ({ header }) => header.querySelector('.qa-runs-section-toggle');
