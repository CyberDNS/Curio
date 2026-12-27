import { useState, useEffect, useRef, useMemo } from "react";
import { getProxiedImageUrl } from "../../../services/api";
import type { Article } from "../../../types";
import {
  PICTURE_FADE_MS,
  onReducedMotionChange,
  prefersReducedMotion,
  registerPicture,
} from "./pictureTurns";

interface ArticleImageProps {
  article: Article;
  className?: string;
  onClick?: () => void;
  /**
   * Let the picture change to the article's other images. The pictures of a
   * page take turns, so only one of them changes at a time.
   */
  enableCycling?: boolean;
}

/** All images of an article, the main one first, without repeats */
function collectImages(article: Article): string[] {
  const images: string[] = [];
  if (article.image_url) images.push(article.image_url);
  article.image_urls?.forEach((url) => {
    if (url && !images.includes(url)) images.push(url);
  });
  return images;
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

  const allImages = useMemo(
    () => collectImages(article).filter((url) => !brokenImages.includes(url)),
    [article, brokenImages]
  );

  // Start at a random image, so that cards with the same images differ
  const [currentImageIndex, setCurrentImageIndex] = useState(() =>
    Math.floor(Math.random() * Math.max(allImages.length, 1))
  );
  // Whether this picture has its turn and fades in its next image
  const [turning, setTurning] = useState(false);
  const [fading, setFading] = useState(false);
  const [reducedMotion, setReducedMotion] = useState(prefersReducedMotion);

  const containerRef = useRef<HTMLDivElement>(null);
  const turnRef = useRef<{
    done: () => void;
    timer: ReturnType<typeof setTimeout> | null;
  } | null>(null);

  const cycles =
    enableCycling && !imageError && allImages.length > 1 && !reducedMotion;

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
      turnRef.current = { done, timer: null };
      setTurning(true);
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

  const showsCounter = enableCycling && allImages.length > 1;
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
      {showsCounter ? (
        layers.map(({ url, incoming }) => (
          <img
            key={url}
            src={getProxiedImageUrl(url) ?? undefined}
            alt={incoming ? "" : displayTitle}
            aria-hidden={incoming || undefined}
            data-incoming={incoming || undefined}
            className={`picture-layer w-full h-full object-cover ${
              incoming ? `absolute inset-0 ${fading ? "opacity-100" : "opacity-0"}` : ""
            } ${onClick ? "cursor-pointer" : ""}`}
            style={{ transitionDuration: `${PICTURE_FADE_MS}ms` }}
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
