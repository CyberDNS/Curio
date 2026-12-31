/**
 * jsdom has no IntersectionObserver. This stand-in records every observer so
 * a test can make an element "visible" with showElement().
 */
type Callback = (entries: Partial<IntersectionObserverEntry>[]) => void;

const observers = new Set<MockIntersectionObserver>();

class MockIntersectionObserver {
  readonly elements = new Set<Element>();
  constructor(private readonly callback: Callback) {
    observers.add(this);
  }
  observe(element: Element) {
    this.elements.add(element);
  }
  unobserve(element: Element) {
    this.elements.delete(element);
  }
  disconnect() {
    this.elements.clear();
    observers.delete(this);
  }
  takeRecords() {
    return [];
  }
  trigger(element: Element, entry: Partial<IntersectionObserverEntry>) {
    this.callback([{ target: element, ...entry }]);
  }
}

/** How much of an element is on screen, for showElement() */
export interface Visibility {
  /** Share of the element on screen */
  ratio: number;
  /** Height of the part on screen, and of the screen */
  visibleHeight?: number;
  screenHeight?: number;
}

/** Tells every observer of the element that it is (or is no longer) on
 * screen; wholly, unless a visibility is given */
export function showElement(
  element: Element,
  isIntersecting = true,
  visibility: Visibility = { ratio: isIntersecting ? 1 : 0 }
) {
  const { ratio, visibleHeight = 0, screenHeight = 800 } = visibility;
  const entry = {
    isIntersecting,
    intersectionRatio: ratio,
    intersectionRect: { height: visibleHeight } as DOMRectReadOnly,
    rootBounds: { height: screenHeight } as DOMRectReadOnly,
  };
  for (const observer of observers) {
    if (observer.elements.has(element)) {
      observer.trigger(element, entry);
    }
  }
}

export function installIntersectionObserver() {
  Object.defineProperty(window, "IntersectionObserver", {
    writable: true,
    configurable: true,
    value: MockIntersectionObserver,
  });
}
