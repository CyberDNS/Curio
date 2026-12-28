import { describe, it, expect, beforeEach, afterEach, vi } from "vitest";
import { render, act, fireEvent } from "@testing-library/react";
import ArticleImage from "../../components/Articles/sub-components/ArticleImage";
import {
  PICTURE_FADE_MS,
  PICTURE_MOTION_MS,
  PICTURE_PAUSE_MS,
} from "../../components/Articles/sub-components/pictureTurns";
import { buildArticle } from "../../test/mockData";
import type { Article, StorySource } from "../../types";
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

function singleArticle(id: number) {
  return buildArticle({
    id,
    image_url: null,
    image_urls: [`https://example.com/${id}-only.jpg`],
  });
}

function renderCards(count: number, make: (id: number) => Article = cyclingArticle) {
  const articles = Array.from({ length: count }, (_, i) => make(i + 1));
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

/** What a card shows: its counter, the image that is fully visible, its framing */
function shown(card: HTMLElement) {
  const base = card.querySelector("img:not([data-incoming])");
  return `${card.textContent} ${base?.getAttribute("src")} ${zoomed(card)}`;
}

/** Whether a picture with one image is zoomed in */
function zoomed(card: HTMLElement) {
  return card.querySelector("img[data-zoomed]") !== null;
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

  it("lets every card with only one picture take its turn, one at a time", () => {
    const { container, cards, pictureOf } = renderCards(4, singleArticle);
    act(() => cards.forEach((card) => showElement(pictureOf(card))));

    const turns: { card: HTMLElement; at: number }[] = [];
    let now = 0;
    runSteps(container, cards, MANY_STEPS, (changed) => {
      now += STEP_MS;
      expect(changed.length).toBeLessThanOrEqual(1);
      changed.forEach((card) => turns.push({ card, at: now }));
    });

    expect(new Set(turns.map(({ card }) => card)).size).toBe(4);
    // Each moves for a while and the page rests before the next one starts
    for (let i = 1; i < turns.length; i++) {
      expect(turns[i].at - turns[i - 1].at).toBeGreaterThanOrEqual(
        PICTURE_MOTION_MS + PICTURE_PAUSE_MS
      );
    }
    // The picture zooms in on one turn and back out on the next, never further
    const first = turns.filter(({ card }) => card === cards[0]);
    expect(first.length).toBeGreaterThanOrEqual(2);
    expect(container.textContent).not.toContain("/");
  });

  it("zooms a single picture slowly inside its frame, then holds still", () => {
    const { container, cards, pictureOf } = renderCards(1, singleArticle);
    act(() => showElement(pictureOf(cards[0])));
    const img = () => container.querySelector("img")!;

    act(() => {
      vi.advanceTimersByTime(PICTURE_PAUSE_MS);
    });
    expect(img().style.transform).toBe("scale(1.08)");
    expect(img().style.transitionDuration).toContain(`${PICTURE_MOTION_MS}ms`);
    expect(container.querySelector("img[data-incoming]")).toBeNull();

    // Still during the rest after the turn
    act(() => {
      vi.advanceTimersByTime(PICTURE_MOTION_MS + PICTURE_PAUSE_MS - STEP_MS);
    });
    expect(img().style.transform).toBe("scale(1.08)");

    // The next turn zooms back out
    act(() => {
      vi.advanceTimersByTime(STEP_MS);
    });
    expect(img().style.transform).toBe("");
  });

  it("moves only one picture at a time on a page with single and several pictures", () => {
    const { container, cards, pictureOf } = renderCards(4, (id) =>
      id % 2 ? singleArticle(id) : cyclingArticle(id)
    );
    act(() => cards.forEach((card) => showElement(pictureOf(card))));

    // A card is moving while it fades or for the motion after it zoomed
    const zoomedAt = new Map<HTMLElement, number>();
    const hadTurn = new Set<HTMLElement>();
    let now = 0;
    runSteps(container, cards, MANY_STEPS, (changed, inProgress) => {
      now += STEP_MS;
      changed.forEach((card) => {
        hadTurn.add(card);
        if (!card.querySelector("[data-incoming]") && card.textContent === "") {
          zoomedAt.set(card, now);
        }
      });
      const moving = new Set(inProgress);
      zoomedAt.forEach((at, card) => {
        if (now - at < PICTURE_MOTION_MS) moving.add(card);
      });
      expect(moving.size).toBeLessThanOrEqual(1);
    });
    expect(hadTurn.size).toBe(4);
  });

  it("gives no turn to single pictures that are off screen", () => {
    const { container, cards, pictureOf } = renderCards(3, singleArticle);
    act(() => showElement(pictureOf(cards[1])));

    const hadTurn = new Set<HTMLElement>();
    runSteps(container, cards, MANY_STEPS, (changed) => {
      changed.forEach((card) => hadTurn.add(card));
    });
    expect(hadTurn).toEqual(new Set([cards[1]]));
  });

  it("keeps single pictures still with reduced motion, also when it is switched on mid-turn", () => {
    const setReducedMotion = mockReducedMotion(true);
    const { container, cards, pictureOf } = renderCards(3, singleArticle);
    act(() => cards.forEach((card) => showElement(pictureOf(card))));

    runSteps(container, cards, MANY_STEPS, (changed) => {
      expect(changed).toEqual([]);
    });

    setReducedMotion(false);
    act(() => cards.forEach((card) => showElement(pictureOf(card))));
    act(() => {
      vi.advanceTimersByTime(PICTURE_PAUSE_MS);
    });
    expect(cards.filter(zoomed)).toHaveLength(1);

    // Switched on in the middle of a turn: the picture is still at once
    setReducedMotion(true);
    expect(cards.filter(zoomed)).toEqual([]);
    container.querySelectorAll("img").forEach((img) => {
      expect(img.style.transform).toBe("");
    });
    runSteps(container, cards, MANY_STEPS, (changed) => {
      expect(changed).toEqual([]);
    });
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

function source(id: number, overrides: Partial<StorySource> = {}): StorySource {
  return {
    id,
    title: `Source ${id}`,
    llm_title: null,
    link: `https://example.com/source-${id}`,
    feed_source_title: `Paper ${id}`,
    source_name: null,
    language: "en",
    is_paywalled: false,
    is_read: false,
    image_url: `https://example.com/source-${id}.jpg`,
    ...overrides,
  };
}

describe("pictures of a story's other sources", () => {
  function storyArticle() {
    return buildArticle({
      id: 20,
      image_url: null,
      image_urls: ["https://example.com/lead.jpg"],
      story_sources: [
        source(21),
        // The same picture as the lead's is not shown twice
        source(22, { image_url: "https://example.com/lead.jpg" }),
        source(23, { image_url: null }),
        source(24),
      ],
    });
  }

  /** Waits for the next turn and lets its image fade in */
  function nextTurn(container: HTMLElement) {
    act(() => {
      vi.advanceTimersByTime(PICTURE_PAUSE_MS);
    });
    const incoming = container.querySelector("img[data-incoming]");
    if (incoming) fireEvent.load(incoming);
    act(() => {
      vi.advanceTimersByTime(PICTURE_FADE_MS);
    });
  }

  const src = (container: HTMLElement) =>
    container.querySelector("img:not([data-incoming])")?.getAttribute("src") ?? "";

  it("shows the lead's picture first, then each source's in turn with its credit", () => {
    const { container } = render(<ArticleImage article={storyArticle()} enableCycling />);
    act(() => showElement(container.firstElementChild!));

    expect(src(container)).toContain("lead.jpg");
    expect(container.textContent).toBe("1 / 3");

    nextTurn(container);
    expect(src(container)).toContain("source-21.jpg");
    expect(container.textContent).toContain("Paper 21");
    expect(container.textContent).toContain("2 / 3");

    nextTurn(container);
    expect(src(container)).toContain("source-24.jpg");
    expect(container.textContent).toContain("Paper 24");

    nextTurn(container);
    expect(src(container)).toContain("lead.jpg");
    expect(container.textContent).toBe("1 / 3");
  });

  it("leaves out a source's picture that fails to load", () => {
    const { container } = render(<ArticleImage article={storyArticle()} enableCycling />);
    act(() => showElement(container.firstElementChild!));

    act(() => {
      vi.advanceTimersByTime(PICTURE_PAUSE_MS);
    });
    fireEvent.error(container.querySelector("img[data-incoming]")!);
    expect(src(container)).toContain("lead.jpg");
    expect(container.textContent).toBe("1 / 2");

    nextTurn(container);
    expect(src(container)).toContain("source-24.jpg");
  });

  it("keeps the picture still and without sources where pictures do not move", () => {
    const { container } = render(<ArticleImage article={storyArticle()} />);
    act(() => {
      vi.advanceTimersByTime(MANY_STEPS * STEP_MS);
    });
    expect(container.querySelectorAll("img")).toHaveLength(1);
    expect(src(container)).toContain("lead.jpg");
    expect(container.textContent).toBe("");
    expect(container.querySelector("img")!.style.transform).toBe("");
  });

  it("keeps a single picture still where pictures do not move", () => {
    const { container } = render(<ArticleImage article={singleArticle(30)} />);
    act(() => {
      vi.advanceTimersByTime(MANY_STEPS * STEP_MS);
    });
    expect(container.querySelector("img")!.style.transform).toBe("");
    expect(container.querySelector("img[data-zoomed]")).toBeNull();
  });
});
