// @ts-check
// A width from qaboard.yaml (e.g. outputs.style.width: 1180px), as a maximum: narrower when the page is, e.g. when
// the View options take room on the right
/** @type {(width?: number | string | null) => string | undefined} */
export const at_most = width => width === undefined || width === null || width === ''
  ? undefined
  : `min(${typeof width === 'number' ? `${width}px` : width}, 100%)`;
