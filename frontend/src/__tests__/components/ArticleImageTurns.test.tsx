import { describe, it, expect, beforeEach, afterEach, vi } from "vitest";
import { render, act, fireEvent } from "@testing-library/react";
import ArticleImage from "../../components/Articles/sub-components/ArticleImage";
import {
  PICTURE_FADE_MS,
  PICTURE_PAUSE_MS,
} from "../../components/Articles/sub-components/pictureTurns";
import { buildArticle } from "../../test/mockData";
import { showElement } from "../../test/intersectionObserver";

const STEP_MS = 100;

function cyclingArticle(id: number) {
  return buildArticle({
    id,
    image_url: `https://example.com/${id}-a.jpg`,
    image_urls: [
      `https://example.com/${id}-a.jpg`,
      `https://example.com/${id}-b.jpg`,
      `https://example.com/${id}-c.jpg`,
    ],
  });
}

function renderCards(count: number) {
  const articles = Array.from({ length: count }, (_, i) => cyclingArticle(i + 1));
  const { container, unmount } = render(
    <div>
      {articles.map((article) => (
        <div key={article.id} data-card={article.id}>
          <ArticleImage article={article} enableCycling />
        </div>
      ))}
    </div>
  );
  const cards = Array.from(container.querySelectorAll<HTMLElement>("[data-card]"));
  const pictureOf = (card: HTMLElement) => card.firstElementChild as HTMLElement;
  return { container, cards, pictureOf, unmount };
}

/** What a card shows: its counter and the image that is fully visible */
function shown(card: HTMLElement) {
  const base = card.querySelector("img:not([data-incoming])");
  return `${card.textContent} ${base?.getAttribute("src")}`;
}

/** Whether a card is in the middle of a change */
function changing(card: HTMLElement) {
  return card.querySelector("img[data-incoming]") !== null;
}

/** Lets time pass in small steps, loading every image that fades in */
function runSteps(
  container: HTMLElement,
  cards: HTMLElement[],
  steps: number,
  onStep: (changed: HTMLElement[], inProgress: HTMLElement[]) => void
) {
  let before = cards.map(shown);
  for (let i = 0; i < steps; i++) {
    act(() => {
      vi.advanceTimersByTime(STEP_MS);
    });
    container.querySelectorAll("img[data-incoming]").forEach((img) => {
      fireEvent.load(img);
    });
    const after = cards.map(shown);
    onStep(
      cards.filter((_, index) => after[index] !== before[index]),
      cards.filter(changing)
    );
    before = after;
  }
}

function mockReducedMotion(initial: boolean) {
  let matches = initial;
  const listeners = new Set<() => void>();
  window.matchMedia = vi.fn().mockImplementation((query: string) => ({
    get matches() {
      return query.includes("prefers-reduced-motion") && matches;
    },
    media: query,
    onchange: null,
    addListener: vi.fn(),
    removeListener: vi.fn(),
    addEventListener: (_: string, listener: () => void) => listeners.add(listener),
    removeEventListener: (_: string, listener: () => void) => listeners.delete(listener),
    dispatchEvent: vi.fn(),
  }));
  return (value: boolean) => {
    matches = value;
    act(() => listeners.forEach((listener) => listener()));
  };
}

const originalMatchMedia = window.matchMedia;
// Enough steps for many turns of the whole page
const MANY_STEPS = Math.ceil((12 * (PICTURE_PAUSE_MS + PICTURE_FADE_MS)) / STEP_MS);

beforeEach(() => {
  vi.useFakeTimers();
  vi.spyOn(Math, "random").mockReturnValue(0);
});

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
  window.matchMedia = originalMatchMedia;
});

describe("cycling pictures on a page", () => {
  it("changes at most one picture at a time and lets every visible card take turns", () => {
    const { container, cards, pictureOf } = renderCards(5);
    act(() => cards.forEach((card) => showElement(pictureOf(card))));

    const hadTurn = new Set<HTMLElement>();
    runSteps(container, cards, MANY_STEPS, (changed, inProgress) => {
      expect(changed.length).toBeLessThanOrEqual(1);
      expect(inProgress.length).toBeLessThanOrEqual(1);
      changed.forEach((card) => hadTurn.add(card));
    });

    expect(hadTurn.size).toBe(5);
  });

  it("fades the next picture in before it replaces the old one", () => {
    const { container, cards, pictureOf } = renderCards(1);
    act(() => showElement(pictureOf(cards[0])));

    act(() => {
      vi.advanceTimersByTime(PICTURE_PAUSE_MS);
    });
    const incoming = container.querySelector("img[data-incoming]")!;
    expect(incoming.className).toContain("opacity-0");
    expect(cards[0].textContent).toContain("1 / 3");

    fireEvent.load(incoming);
    expect(incoming.className).toContain("opacity-100");
    expect(cards[0].textContent).toContain("1 / 3");

    act(() => {
      vi.advanceTimersByTime(PICTURE_FADE_MS);
    });
    expect(cards[0].textContent).toContain("2 / 3");
    expect(container.querySelector("img[data-incoming]")).toBeNull();
  });

  it("leaves out a next picture that fails to load", () => {
    const { container, cards, pictureOf } = renderCards(1);
    act(() => showElement(pictureOf(cards[0])));

    act(() => {
      vi.advanceTimersByTime(PICTURE_PAUSE_MS);
    });
    fireEvent.error(container.querySelector("img[data-incoming]")!);

    expect(cards[0].textContent).toContain("1 / 2");
    expect(container.querySelector("img[data-incoming]")).toBeNull();
    expect(container.querySelector("img")?.getAttribute("src")).toContain("1-a.jpg");
  });

  it("gives no turn to cards that are off screen", () => {
    const { container, cards, pictureOf } = renderCards(4);
    act(() => {
      showElement(pictureOf(cards[0]));
      showElement(pictureOf(cards[1]));
    });

    const hadTurn = new Set<HTMLElement>();
    runSteps(container, cards, MANY_STEPS, (changed) => {
      changed.forEach((card) => hadTurn.add(card));
    });
    expect(hadTurn).toEqual(new Set([cards[0], cards[1]]));

    // Scrolled out of view: nothing changes any more
    act(() => {
      showElement(pictureOf(cards[0]), false);
      showElement(pictureOf(cards[1]), false);
    });
    runSteps(container, cards, MANY_STEPS, (changed, inProgress) => {
      expect(changed).toEqual([]);
      expect(inProgress).toEqual([]);
    });

    // Back in view: it takes part again
    act(() => showElement(pictureOf(cards[3])));
    const backInView = new Set<HTMLElement>();
    runSteps(container, cards, MANY_STEPS, (changed) => {
      changed.forEach((card) => backInView.add(card));
    });
    expect(backInView).toEqual(new Set([cards[3]]));
  });

  it("never gives a turn to a card with only one picture", () => {
    const article = buildArticle({
      id: 9,
      image_url: "https://example.com/only.jpg",
      image_urls: ["https://example.com/only.jpg"],
    });
    const { container } = render(<ArticleImage article={article} enableCycling />);
    act(() => showElement(container.firstElementChild!));

    act(() => {
      vi.advanceTimersByTime(3 * PICTURE_PAUSE_MS);
    });
    expect(container.querySelector("img[data-incoming]")).toBeNull();
    expect(container.textContent).not.toContain("/");
  });

  it("shows still pictures when the reader asks for reduced motion", () => {
    const setReducedMotion = mockReducedMotion(true);
    const { container, cards, pictureOf } = renderCards(3);
    act(() => cards.forEach((card) => showElement(pictureOf(card))));

    runSteps(container, cards, MANY_STEPS, (changed, inProgress) => {
      expect(changed).toEqual([]);
      expect(inProgress).toEqual([]);
    });

    // Turning the setting off while the page is open lets pictures move again
    setReducedMotion(false);
    act(() => cards.forEach((card) => showElement(pictureOf(card))));
    const hadTurn = new Set<HTMLElement>();
    runSteps(container, cards, MANY_STEPS, (changed) => {
      changed.forEach((card) => hadTurn.add(card));
    });
    expect(hadTurn.size).toBe(3);

    // And turning it on stops them again, without a reload
    setReducedMotion(true);
    runSteps(container, cards, MANY_STEPS, (changed, inProgress) => {
      expect(changed).toEqual([]);
      expect(inProgress).toEqual([]);
    });
  });
});
