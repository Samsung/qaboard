import { describe, it, expect, vi, afterEach, beforeEach } from "vitest";
import { act, render } from "@testing-library/react";

import { KeepHeight, QUIET_MS, MAX_MS } from "../KeepHeight";

// jsdom has no layout: the test says the content's height, as the browser's ResizeObserver would
let observers = [];
const resize = height => act(() => {
  for (const callback of observers) callback([{ contentRect: { height } }]);
});

beforeEach(() => {
  observers = [];
  vi.useFakeTimers();
  vi.stubGlobal("ResizeObserver", class {
    constructor(callback) { this.callback = callback; }
    observe() { observers.push(this.callback); }
    disconnect() { observers = observers.filter(callback => callback !== this.callback); }
  });
});
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

const page = (id, settled) => <KeepHeight id={id} settled={settled}><p>results of {id}</p></KeepHeight>;
const kept = container => container.firstChild.style.minHeight;

describe("KeepHeight", () => {
  it("keeps the page's height while other results load, until their height stops changing", () => {
    const { container, rerender } = render(page("a", true));
    resize(3000);
    expect(kept(container)).toBe("");

    // other results: their placeholder is smaller
    rerender(page("b", false));
    resize(400);
    expect(kept(container)).toBe("3000px");
    // they load...
    act(() => vi.advanceTimersByTime(QUIET_MS * 2));
    expect(kept(container)).toBe("3000px");
    // ...then their cards grow and shrink as their files load
    rerender(page("b", true));
    resize(3500);
    act(() => vi.advanceTimersByTime(QUIET_MS - 100));
    resize(2800);
    act(() => vi.advanceTimersByTime(QUIET_MS - 100));
    expect(kept(container)).toBe("3000px");
    act(() => vi.advanceTimersByTime(200));
    expect(kept(container)).toBe("");
  });

  it("keeps the tallest height through quick changes, and not forever", () => {
    const { container, rerender } = render(page("a", false));
    resize(3000);
    rerender(page("b", false));
    resize(500);
    rerender(page("c", false));
    expect(kept(container)).toBe("3000px");
    act(() => vi.advanceTimersByTime(MAX_MS));
    expect(kept(container)).toBe("");
  });
});
