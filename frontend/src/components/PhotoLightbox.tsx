import { useEffect, useRef, useState, type ReactNode } from "react";
import { Link2, Link2Off, X } from "lucide-react";
import { ImageViewer, type LinkedView } from "./ImageViewer";

export interface LightboxPhoto {
  id: number;
  caption?: string;
}

/**
 * Full-screen viewer for one photo, or two photos side by side (same-grave comparison).
 * Reuses ImageViewer, so each photo has its own zoom, pan, rotation, brightness, contrast and
 * enhancement controls. Full-resolution images are always loaded. Zoom/pan can be linked.
 * Escape closes. `footer` carries decision buttons (same grave / different graves).
 */
export function PhotoLightbox({
  photos,
  title,
  footer,
  onClose,
}: {
  photos: LightboxPhoto[];
  title?: string;
  footer?: ReactNode;
  onClose: () => void;
}) {
  const compare = photos.length > 1;
  const [synced, setSynced] = useState(false);
  const [shared, setShared] = useState<LinkedView | null>(null);
  const closeRef = useRef(onClose);
  closeRef.current = onClose;

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.preventDefault();
        closeRef.current();
      }
    };
    window.addEventListener("keydown", onKey);
    const prev = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    return () => {
      window.removeEventListener("keydown", onKey);
      document.body.style.overflow = prev;
    };
  }, []);

  const ids = photos.map((p) => p.id).join("-");
  useEffect(() => setShared(null), [ids]);

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-label={compare ? "Compare photographs" : "Photograph viewer"}
      className="fixed inset-0 z-50 flex flex-col bg-ink-950"
      data-testid="photo-lightbox"
    >
      <div className="flex items-center gap-3 border-b border-ink-800 bg-ink-900 px-4 py-2 text-sm text-ink-200">
        <span className="font-medium">{title ?? (compare ? "Compare photographs" : `Photo #${photos[0]?.id}`)}</span>
        {compare && (
          <label className="ml-2 flex cursor-pointer items-center gap-1.5 text-xs text-ink-300" title="Link zoom and pan of both photos">
            <input type="checkbox" checked={synced} onChange={(e) => setSynced(e.target.checked)} className="accent-accent-500" />
            {synced ? <Link2 className="size-4" /> : <Link2Off className="size-4" />}
            Synchronize zoom &amp; pan
          </label>
        )}
        <span className="ml-auto hidden text-xs text-ink-500 sm:inline">
          Wheel zoom · drag to pan · +/− · R rotate · 0 fit · Esc close
        </span>
        <button
          type="button"
          onClick={onClose}
          aria-label="Close viewer (Esc)"
          title="Close (Esc)"
          className="rounded-md p-1.5 text-ink-300 hover:bg-ink-800 hover:text-ink-100"
        >
          <X className="size-5" />
        </button>
      </div>

      <div className={`grid min-h-0 flex-1 gap-px bg-ink-800 ${compare ? "grid-cols-2" : "grid-cols-1"}`}>
        {photos.map((p, i) => (
          <div key={p.id} className="flex min-h-0 min-w-0 flex-col bg-ink-950">
            <div className="flex items-center justify-between border-b border-ink-800 bg-ink-900 px-3 py-1.5 text-sm">
              <span className="font-mono font-medium text-ink-100">Photo #{p.id}</span>
              {p.caption && <span className="truncate pl-3 text-xs text-ink-400">{p.caption}</span>}
            </div>
            <div className="min-h-0 flex-1">
              <ImageViewer
                photoId={p.id}
                available
                alwaysFull
                keyboard={i === 0}
                viewerId={`v${i}`}
                linked={synced ? shared : null}
                onViewChange={synced ? setShared : undefined}
              />
            </div>
          </div>
        ))}
      </div>

      {footer && (
        <div className="flex flex-wrap items-center justify-center gap-3 border-t border-ink-800 bg-ink-900 px-4 py-3">
          {footer}
        </div>
      )}
    </div>
  );
}
