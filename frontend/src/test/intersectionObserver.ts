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
  trigger(element: Element, isIntersecting: boolean) {
    this.callback([{ target: element, isIntersecting }]);
  }
}

/** Tells every observer of the element that it is (or is no longer) on screen */
export function showElement(element: Element, isIntersecting = true) {
  for (const observer of observers) {
    if (observer.elements.has(element)) {
      observer.trigger(element, isIntersecting);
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
