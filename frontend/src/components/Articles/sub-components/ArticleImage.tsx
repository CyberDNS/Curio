import { useState, useEffect, useRef, useMemo } from "react";
import { getProxiedImageUrl } from "../../../services/api";
import type { Article } from "../../../types";
import { sourceName } from "./StorySources";
import {
  PICTURE_FADE_MS,
  PICTURE_MOTION_MS,
  onReducedMotionChange,
  prefersReducedMotion,
  registerPicture,
} from "./pictureTurns";

interface ArticleImageProps {
  article: Article;
  className?: string;
  onClick?: () => void;
  /**
   * Let the picture move: it changes to the article's other images and those
   * of its story's other sources, or, with only one image, zooms slowly. The
   * pictures of a page take turns, so only one of them moves at a time.
   */
  enableCycling?: boolean;
}

interface Picture {
  url: string;
  /** The other source of the story the picture comes from */
  credit: string | null;
}

/** How far a picture with only one image zooms in on every other turn */
const ZOOM = "scale(1.08)";

/**
 * All images of an article, the main one first, without repeats. With
 * `withSources`, the pictures of the story's other sources follow.
 */
function collectPictures(article: Article, withSources: boolean): Picture[] {
  const pictures: Picture[] = [];
  const add = (url: string | null | undefined, credit: string | null) => {
    if (url && !pictures.some((picture) => picture.url === url)) {
      pictures.push({ url, credit });
    }
  };
  add(article.image_url, null);
  article.image_urls?.forEach((url) => add(url, null));
  if (withSources) {
    article.story_sources?.forEach((source) => add(source.image_url, sourceName(source)));
  }
  return pictures;
}

/**
 * Displays an article image with proxy support, error handling,
 * and optionally changing to the article's other images
 */
export default function ArticleImage({
  article,
  className = "",
  onClick,
  enableCycling = false,
}: ArticleImageProps) {
  // The article whose image failed to load, so that another article starts afresh
  const [failedArticleId, setFailedArticleId] = useState<number | null>(null);
  const imageError = failedArticleId === article.id;
  // Other images of the article that failed to load and are left out
  const [brokenImages, setBrokenImages] = useState<string[]>([]);

  const pictures = useMemo(
    () =>
      collectPictures(article, enableCycling).filter(
        ({ url }) => !brokenImages.includes(url)
      ),
    [article, enableCycling, brokenImages]
  );
  const allImages = useMemo(() => pictures.map(({ url }) => url), [pictures]);

  // Start at a random image of the article's own, so that cards with the
  // same images differ and other sources' pictures only come later
  const [currentImageIndex, setCurrentImageIndex] = useState(() => {
    const own = pictures.filter(({ credit }) => credit === null).length;
    return Math.floor(Math.random() * Math.max(own, 1));
  });
  // Whether this picture has its turn and fades in its next image
  const [turning, setTurning] = useState(false);
  const [fading, setFading] = useState(false);
  // A picture with only one image zooms in on one turn and out on the next,
  // so that its framing never drifts further than one step
  const [zoomed, setZoomed] = useState(false);
  const [reducedMotion, setReducedMotion] = useState(prefersReducedMotion);

  const containerRef = useRef<HTMLDivElement>(null);
  const turnRef = useRef<{
    done: () => void;
    timer: ReturnType<typeof setTimeout> | null;
  } | null>(null);

  const severalImages = allImages.length > 1;
  const cycles =
    enableCycling && !imageError && allImages.length > 0 && !reducedMotion;
  // Read when a turn starts, so that the picture need not register again
  // when one of its images fails and leaves it with fewer
  const severalImagesRef = useRef(severalImages);
  useEffect(() => {
    severalImagesRef.current = severalImages;
  }, [severalImages]);

  useEffect(() => {
    if (!enableCycling) return;
    return onReducedMotionChange(() => setReducedMotion(prefersReducedMotion()));
  }, [enableCycling]);

  // Take part in the page's turns while the picture can change
  useEffect(() => {
    if (!cycles) return;

    const endTurn = () => {
      const turn = turnRef.current;
      if (turn?.timer) clearTimeout(turn.timer);
      turnRef.current = null;
      setTurning(false);
      setFading(false);
    };

    const handle = registerPicture((done) => {
      if (severalImagesRef.current) {
        turnRef.current = { done, timer: null };
        setTurning(true);
        return endTurn;
      }
      // Only one image: move slowly inside the frame, then hold still
      setZoomed((value) => !value);
      const turn = {
        done,
        timer: setTimeout(() => {
          turnRef.current = null;
          done();
        }, PICTURE_MOTION_MS),
      };
      turnRef.current = turn;
      return endTurn;
    });

    const element = containerRef.current;
    let observer: IntersectionObserver | null = null;
    if (element && typeof window.IntersectionObserver === "function") {
      observer = new IntersectionObserver((entries) => {
        for (const entry of entries) {
          if (entry.target === element) {
            handle.setVisible(Boolean(entry.isIntersecting));
          }
        }
      });
      observer.observe(element);
    } else {
      handle.setVisible(true);
    }

    return () => {
      observer?.disconnect();
      handle.unregister();
      endTurn();
    };
  }, [cycles]);

  if (allImages.length === 0 || imageError) {
    return null;
  }

  const shownIndex = currentImageIndex % allImages.length;
  const currentImage = allImages[shownIndex];
  const proxiedUrl = getProxiedImageUrl(currentImage);
  const displayTitle = article.llm_title || article.title;

  if (!proxiedUrl) {
    return null;
  }

  const showsCounter = enableCycling && severalImages;
  const credit = enableCycling ? pictures[shownIndex].credit : null;
  const transform = cycles && zoomed ? ZOOM : undefined;
  const nextImageIndex = (shownIndex + 1) % allImages.length;
  const nextImage = cycles && turning ? allImages[nextImageIndex] : null;

  const handleCurrentFailed = () => setFailedArticleId(article.id);

  // The next image has loaded: fade it in, then make it the current one
  const handleNextLoaded = () => {
    const turn = turnRef.current;
    if (!turn || turn.timer) return;
    setFading(true);
    turn.timer = setTimeout(() => {
      turnRef.current = null;
      setCurrentImageIndex(nextImageIndex);
      setTurning(false);
      setFading(false);
      turn.done();
    }, PICTURE_FADE_MS);
  };

  // The next image failed: leave it out and end the turn without a change
  const handleNextFailed = () => {
    const turn = turnRef.current;
    if (!turn) return;
    if (turn.timer) clearTimeout(turn.timer);
    turnRef.current = null;
    setTurning(false);
    setFading(false);
    const url = allImages[nextImageIndex];
    const remaining = allImages.filter((image) => image !== url);
    setBrokenImages((broken) => [...broken, url]);
    setCurrentImageIndex(Math.max(remaining.indexOf(currentImage), 0));
    turn.done();
  };

  // Keyed by image, so that the image that faded in stays the same element
  // when it becomes the current one and is not loaded again
  const layers = [{ url: currentImage, incoming: false }];
  if (nextImage) layers.push({ url: nextImage, incoming: true });

  return (
    <div ref={containerRef} className={`overflow-hidden relative group ${className}`}>
      {enableCycling ? (
        layers.map(({ url, incoming }) => (
          <img
            key={url}
            src={getProxiedImageUrl(url) ?? undefined}
            alt={incoming ? "" : displayTitle}
            aria-hidden={incoming || undefined}
            data-incoming={incoming || undefined}
            data-zoomed={(!incoming && transform !== undefined) || undefined}
            className={`picture-layer w-full h-full object-cover ${
              incoming ? `absolute inset-0 ${fading ? "opacity-100" : "opacity-0"}` : ""
            } ${onClick ? "cursor-pointer" : ""}`}
            style={{
              transform,
              // In the order of the transition properties: opacity, transform
              transitionDuration: `${PICTURE_FADE_MS}ms, ${PICTURE_MOTION_MS}ms`,
            }}
            onLoad={incoming ? handleNextLoaded : undefined}
            onError={incoming ? handleNextFailed : handleCurrentFailed}
            onClick={onClick}
          />
        ))
      ) : (
        <img
          src={proxiedUrl}
          alt={displayTitle}
          className={`w-full h-full object-cover ${
            onClick ? "cursor-pointer hover:opacity-90 transition-opacity" : ""
          }`}
          onError={handleCurrentFailed}
          onClick={onClick}
        />
      )}

      {/* The other source the picture comes from */}
      {credit && (
        <div className="absolute bottom-2 left-2 bg-black/70 text-white px-2 py-1 rounded-sm text-xs">
          {credit}
        </div>
      )}

      {/* Image counter indicator */}
      {showsCounter && (
        <div className="absolute bottom-2 right-2 bg-black/70 text-white px-2 py-1 rounded-sm text-xs">
          {shownIndex + 1} / {allImages.length}
        </div>
      )}

      {/* Click overlay for better UX */}
      {onClick && (
        <div
          className="absolute inset-0 cursor-pointer opacity-0 hover:opacity-100 transition-opacity bg-newspaper-900/10"
          onClick={onClick}
        />
      )}
    </div>
  );
}
