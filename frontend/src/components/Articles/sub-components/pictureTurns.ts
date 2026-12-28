/**
 * Gives the pictures on a page their turn to change, one at a time.
 *
 * Every moving picture registers here while it is mounted and reports
 * whether it is on screen. A single timer for the whole page picks the next
 * visible picture and gives it its turn: it crossfades to its next image, or,
 * with only one image, moves slowly inside its frame. Once that is done the
 * page rests before the next turn. So however many pictures there are, at
 * most one of them moves at any moment.
 *
 * With `prefers-reduced-motion: reduce` no picture gets a turn.
 */

/** How long one crossfade from the old to the new image takes */
export const PICTURE_FADE_MS = 800;
/** How long a picture with only one image moves during its turn */
export const PICTURE_MOTION_MS = 3500;
/** How long the page rests between two turns */
export const PICTURE_PAUSE_MS = 5000;
/** A picture whose next image has not loaded by then loses its turn */
const TURN_TIMEOUT_MS = 4000;

const REDUCED_MOTION_QUERY = "(prefers-reduced-motion: reduce)";

/**
 * Starts a picture's change. Call `done` once the change has finished.
 * Returns a function that cancels the change if it has not finished.
 */
export type TakeTurn = (done: () => void) => () => void;

interface Picture {
  visible: boolean;
  takeTurn: TakeTurn;
}

const pictures: Picture[] = [];
let lastTurn: Picture | null = null;
let turnPicture: Picture | null = null;
let timer: ReturnType<typeof setTimeout> | null = null;
let cancelTurn: (() => void) | null = null;
let motionQuery: MediaQueryList | null = null;

function reducedMotion(): boolean {
  return motionQuery?.matches ?? false;
}

function stop() {
  if (timer !== null) clearTimeout(timer);
  timer = null;
  cancelTurn?.();
  cancelTurn = null;
}

function scheduleNext() {
  if (timer !== null || cancelTurn !== null) return;
  if (pictures.length === 0 || reducedMotion()) return;
  timer = setTimeout(beat, PICTURE_PAUSE_MS);
}

/** The next visible picture after the one that had the last turn */
function nextVisible(): Picture | null {
  const start = lastTurn ? pictures.indexOf(lastTurn) + 1 : 0;
  for (let i = 0; i < pictures.length; i++) {
    const picture = pictures[(start + i) % pictures.length];
    if (picture.visible) return picture;
  }
  return null;
}

function beat() {
  timer = null;
  const picture = nextVisible();
  if (!picture) {
    scheduleNext();
    return;
  }
  lastTurn = picture;
  turnPicture = picture;

  let finished = false;
  let timeout: ReturnType<typeof setTimeout> | null = null;
  let cancel: () => void = () => {};
  const end = () => {
    finished = true;
    if (timeout !== null) clearTimeout(timeout);
    cancelTurn = null;
    turnPicture = null;
  };
  const finish = () => {
    if (finished) return;
    end();
    scheduleNext();
  };
  // Set before the turn starts, so that a turn that ends at once can clear it
  cancelTurn = () => {
    if (finished) return;
    end();
    cancel();
  };
  cancel = picture.takeTurn(finish);
  if (finished) return;
  timeout = setTimeout(() => {
    cancel();
    finish();
  }, TURN_TIMEOUT_MS + Math.max(PICTURE_FADE_MS, PICTURE_MOTION_MS));
}

function onMotionChange() {
  if (reducedMotion()) stop();
  else scheduleNext();
}

function watchMotion() {
  if (motionQuery || typeof window.matchMedia !== "function") return;
  motionQuery = window.matchMedia(REDUCED_MOTION_QUERY);
  motionQuery.addEventListener?.("change", onMotionChange);
}

function unwatchMotion() {
  motionQuery?.removeEventListener?.("change", onMotionChange);
  motionQuery = null;
}

/** Whether the reader asked their system for reduced motion right now */
export function prefersReducedMotion(): boolean {
  if (typeof window.matchMedia !== "function") return false;
  return window.matchMedia(REDUCED_MOTION_QUERY).matches;
}

/** Calls `listener` whenever the reduced-motion preference changes */
export function onReducedMotionChange(listener: () => void): () => void {
  if (typeof window.matchMedia !== "function") return () => {};
  const query = window.matchMedia(REDUCED_MOTION_QUERY);
  query.addEventListener?.("change", listener);
  return () => query.removeEventListener?.("change", listener);
}

/**
 * Adds a picture to the page's turns. Returns a handle to report whether it
 * is on screen, and to leave the turns again.
 */
export function registerPicture(takeTurn: TakeTurn) {
  const picture: Picture = { visible: false, takeTurn };
  pictures.push(picture);
  watchMotion();

  return {
    setVisible(visible: boolean) {
      picture.visible = visible;
      if (visible) scheduleNext();
    },
    unregister() {
      const index = pictures.indexOf(picture);
      if (index === -1) return;
      if (turnPicture === picture) cancelTurn?.();
      if (lastTurn === picture) {
        // Keep the round going from the picture before it
        lastTurn = pictures.length > 1 ? pictures[(index - 1 + pictures.length) % pictures.length] : null;
      }
      pictures.splice(index, 1);
      if (pictures.length === 0) {
        stop();
        unwatchMotion();
        lastTurn = null;
      } else {
        scheduleNext();
      }
    },
  };
}
