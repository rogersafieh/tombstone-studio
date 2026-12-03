import { useCallback, useEffect, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import {
  AlertTriangle,
  Contrast,
  Loader2,
  Maximize,
  RotateCcw,
  RotateCw,
  Sun,
  Undo2,
  ZoomIn,
  ZoomOut,
} from "lucide-react";
import { enhancedUrl, imageUrl } from "../api";
import type { Enhancement } from "../types";

const ENHANCEMENTS: { value: Enhancement; label: string }[] = [
  { value: "none", label: "Original" },
  { value: "clahe", label: "Local contrast (CLAHE)" },
  { value: "gray_clahe", label: "Grayscale + CLAHE" },
  { value: "sharpen", label: "Sharpen" },
  { value: "emboss", label: "Relief / emboss" },
  { value: "threshold", label: "Adaptive threshold" },
];

const MIN_ZOOM = 0.25;
const MAX_ZOOM = 12;
const HIRES_AT = 1.6; // switch from preview to full resolution beyond this zoom

interface Adjustments {
  brightness: number;
  contrast: number;
  invert: boolean;
  enhancement: Enhancement;
}

const DEFAULT_ADJ: Adjustments = { brightness: 100, contrast: 100, invert: false, enhancement: "none" };

function isTyping(e: KeyboardEvent): boolean {
  const t = e.target as HTMLElement | null;
  return !!t && (t.tagName === "INPUT" || t.tagName === "TEXTAREA" || t.tagName === "SELECT" || t.isContentEditable);
}

/** A zoom/pan state shared between two viewers; `origin` is the viewer that produced it. */
export interface LinkedView {
  zoom: number;
  pan: { x: number; y: number };
  origin: string;
}

interface ImageViewerProps {
  photoId: number;
  available: boolean;
  /** Always load the full-resolution image (never a downscaled preview). */
  alwaysFull?: boolean;
  /** Handle +/-/0/R keys on the window (default true; disable on secondary viewers). */
  keyboard?: boolean;
  /** Identifier of this viewer, used to ignore its own linked-view echoes. */
  viewerId?: string;
  /** When set, this viewer follows the shared zoom/pan produced by the other viewer. */
  linked?: LinkedView | null;
  /** Called whenever the user changes zoom/pan (for synchronised comparison). */
  onViewChange?: (v: LinkedView) => void;
}

export function ImageViewer({
  photoId,
  available,
  alwaysFull = false,
  keyboard = true,
  viewerId = "main",
  linked = null,
  onViewChange,
}: ImageViewerProps) {
  const boxRef = useRef<HTMLDivElement>(null);
  const [box, setBox] = useState({ w: 1, h: 1 });
  const [natural, setNatural] = useState({ w: 0, h: 0 });
  const [zoom, setZoom] = useState(1); // relative to "fit"
  const [rotation, setRotation] = useState(0);
  const [pan, setPan] = useState({ x: 0, y: 0 });
  const [adj, setAdj] = useState<Adjustments>(DEFAULT_ADJ);
  const [src, setSrc] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const drag = useRef<{ x: number; y: number; px: number; py: number } | null>(null);

  // Reset geometry on photo change; keep the user's brightness/contrast preferences.
  useEffect(() => {
    setZoom(1);
    setRotation(0);
    setPan({ x: 0, y: 0 });
    setSrc(null);
    setError(null);
  }, [photoId]);

  useLayoutEffect(() => {
    const el = boxRef.current;
    if (!el) return;
    const ro = new ResizeObserver(([entry]) => {
      setBox({ w: entry.contentRect.width, h: entry.contentRect.height });
    });
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  const size: "preview" | "full" = alwaysFull || zoom > HIRES_AT ? "full" : "preview";
  const wanted =
    adj.enhancement === "none" ? imageUrl(photoId, size) : enhancedUrl(photoId, adj.enhancement, size);

  // Preload the wanted image and swap only once decoded, so the view never flashes blank.
  useEffect(() => {
    if (!available) {
      setLoading(false);
      setError("The original file is not available at its recorded location.");
      return;
    }
    let cancelled = false;
    setLoading(true);
    const img = new Image();
    img.onload = () => {
      if (cancelled) return;
      setNatural({ w: img.naturalWidth, h: img.naturalHeight });
      setSrc(wanted);
      setLoading(false);
      setError(null);
    };
    img.onerror = async () => {
      if (cancelled) return;
      setLoading(false);
      try {
        const r = await fetch(wanted);
        const body = await r.json();
        setError(body.detail ?? `Image failed to load (${r.status})`);
      } catch {
        setError("Image failed to load.");
      }
    };
    img.src = wanted;
    return () => {
      cancelled = true;
    };
  }, [wanted, available]);

  const rotated = rotation % 180 !== 0;
  const rw = rotated ? natural.h : natural.w;
  const rh = rotated ? natural.w : natural.h;
  const fit = rw && rh ? Math.min(box.w / rw, box.h / rh) * 0.96 : 1;
  const scale = fit * zoom;

  const zoomRef = useRef(zoom);
  const panRef = useRef(pan);
  zoomRef.current = zoom;
  panRef.current = pan;

  const onViewChangeRef = useRef(onViewChange);
  onViewChangeRef.current = onViewChange;
  const notify = useCallback(
    (z: number, p: { x: number; y: number }) => onViewChangeRef.current?.({ zoom: z, pan: p, origin: viewerId }),
    [viewerId],
  );

  // Follow the other viewer's zoom/pan when linked.
  useEffect(() => {
    if (!linked || linked.origin === viewerId) return;
    zoomRef.current = linked.zoom;
    panRef.current = linked.pan;
    setZoom(linked.zoom);
    setPan(linked.pan);
  }, [linked, viewerId]);

  const zoomAround = useCallback((factor: number, cx = 0, cy = 0) => {
    const z = zoomRef.current;
    const p = panRef.current;
    const nz = Math.min(MAX_ZOOM, Math.max(MIN_ZOOM, z * factor));
    const k = nz / z;
    const np = { x: cx - (cx - p.x) * k, y: cy - (cy - p.y) * k };
    zoomRef.current = nz;
    panRef.current = np;
    setZoom(nz);
    setPan(np);
    notify(nz, np);
  }, [notify]);

  const fitView = useCallback(() => {
    zoomRef.current = 1;
    panRef.current = { x: 0, y: 0 };
    setZoom(1);
    setPan({ x: 0, y: 0 });
    notify(1, { x: 0, y: 0 });
  }, [notify]);

  const rotate = useCallback((delta: number) => {
    setRotation((r) => (r + delta + 360) % 360);
    setPan({ x: 0, y: 0 });
  }, []);

  useEffect(() => {
    if (!keyboard) return;
    const onKey = (e: KeyboardEvent) => {
      if (isTyping(e) || e.ctrlKey || e.metaKey || e.altKey) return;
      if (e.key === "+" || e.key === "=") zoomAround(1.25);
      else if (e.key === "-") zoomAround(0.8);
      else if (e.key === "0") fitView();
      else if (e.key.toLowerCase() === "r") rotate(e.shiftKey ? -90 : 90);
      else return;
      e.preventDefault();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [keyboard, zoomAround, fitView, rotate]);

  // Non-passive wheel listener so we can prevent page scroll while zooming.
  useEffect(() => {
    const el = boxRef.current;
    if (!el) return;
    const onWheel = (e: WheelEvent) => {
      e.preventDefault();
      const r = el.getBoundingClientRect();
      zoomAround(e.deltaY < 0 ? 1.15 : 1 / 1.15, e.clientX - r.left - r.width / 2, e.clientY - r.top - r.height / 2);
    };
    el.addEventListener("wheel", onWheel, { passive: false });
    return () => el.removeEventListener("wheel", onWheel);
  }, [zoomAround]);

  const filter = `brightness(${adj.brightness}%) contrast(${adj.contrast}%)${adj.invert ? " invert(1)" : ""}`;
  const adjusted =
    adj.brightness !== 100 || adj.contrast !== 100 || adj.invert || adj.enhancement !== "none";

  return (
    <div className="flex h-full min-w-0 flex-col">
      <div
        ref={boxRef}
        className="checkerboard relative min-h-0 flex-1 cursor-grab overflow-hidden select-none active:cursor-grabbing"
        onPointerDown={(e) => {
          e.currentTarget.setPointerCapture(e.pointerId);
          drag.current = { x: e.clientX, y: e.clientY, px: pan.x, py: pan.y };
        }}
        onPointerMove={(e) => {
          const d = drag.current;
          if (!d) return;
          const np = { x: d.px + e.clientX - d.x, y: d.py + e.clientY - d.y };
          panRef.current = np;
          setPan(np);
          notify(zoomRef.current, np);
        }}
        onPointerUp={() => (drag.current = null)}
        onPointerCancel={() => (drag.current = null)}
        onDoubleClick={fitView}
        data-testid="image-viewer"
      >
        {src && (
          <img
            src={src}
            alt="Tombstone photograph"
            draggable={false}
            className="pointer-events-none absolute top-1/2 left-1/2 max-w-none"
            style={{
              width: natural.w,
              height: natural.h,
              transform: `translate(-50%, -50%) translate(${pan.x}px, ${pan.y}px) rotate(${rotation}deg) scale(${scale})`,
              filter,
              imageRendering: scale > 2 ? "pixelated" : "auto",
            }}
          />
        )}
        {loading && (
          <div className="absolute top-3 right-3 flex items-center gap-2 rounded-md bg-ink-900/90 px-3 py-1.5 text-xs text-ink-300 ring-1 ring-ink-700">
            <Loader2 className="size-3.5 animate-spin" />
            {src ? "Loading higher resolution…" : "Decoding photo…"}
          </div>
        )}
        {error && (
          <div className="absolute inset-0 grid place-items-center p-8">
            <div className="max-w-md rounded-lg bg-red-950/60 p-5 text-sm text-red-200 ring-1 ring-red-800">
              <div className="mb-1 flex items-center gap-2 font-medium">
                <AlertTriangle className="size-4" /> Cannot display photo
              </div>
              {error}
            </div>
          </div>
        )}
        <div className="pointer-events-none absolute bottom-3 left-3 rounded bg-ink-900/80 px-2 py-1 font-mono text-[11px] text-ink-400">
          {Math.round(zoom * 100)}% · {rotation}° · {size}
          {adjusted && " · adjusted (view only)"}
        </div>
      </div>

      <div className="flex flex-wrap items-center gap-x-4 gap-y-2 border-t border-ink-800 bg-ink-900 px-3 py-2 text-xs text-ink-300">
        <div className="flex items-center gap-1">
          <ToolButton title="Zoom out (-)" onClick={() => zoomAround(0.8)}>
            <ZoomOut className="size-4" />
          </ToolButton>
          <ToolButton title="Zoom in (+)" onClick={() => zoomAround(1.25)}>
            <ZoomIn className="size-4" />
          </ToolButton>
          <ToolButton title="Fit to view (0 / double-click)" onClick={fitView}>
            <Maximize className="size-4" />
          </ToolButton>
          <span className="mx-1 h-5 w-px bg-ink-700" />
          <ToolButton title="Rotate left (Shift+R)" onClick={() => rotate(-90)}>
            <RotateCcw className="size-4" />
          </ToolButton>
          <ToolButton title="Rotate right (R)" onClick={() => rotate(90)}>
            <RotateCw className="size-4" />
          </ToolButton>
        </div>

        <Slider
          icon={<Sun className="size-3.5" />}
          label="Brightness"
          value={adj.brightness}
          onChange={(v) => setAdj((a) => ({ ...a, brightness: v }))}
        />
        <Slider
          icon={<Contrast className="size-3.5" />}
          label="Contrast"
          value={adj.contrast}
          onChange={(v) => setAdj((a) => ({ ...a, contrast: v }))}
        />

        <label className="flex items-center gap-2">
          <span className="text-ink-400">Enhance</span>
          <select
            className="rounded-md border border-ink-700 bg-ink-850 px-2 py-1 text-ink-100 outline-none focus:border-accent-500"
            value={adj.enhancement}
            onChange={(e) => setAdj((a) => ({ ...a, enhancement: e.target.value as Enhancement }))}
            aria-label="Enhancement"
          >
            {ENHANCEMENTS.map((o) => (
              <option key={o.value} value={o.value}>
                {o.label}
              </option>
            ))}
          </select>
        </label>
        <label className="flex cursor-pointer items-center gap-1.5">
          <input
            type="checkbox"
            checked={adj.invert}
            onChange={(e) => setAdj((a) => ({ ...a, invert: e.target.checked }))}
            className="accent-accent-500"
          />
          Invert
        </label>
        <ToolButton
          title="Reset all view adjustments"
          onClick={() => {
            setAdj(DEFAULT_ADJ);
            fitView();
            setRotation(0);
          }}
        >
          <Undo2 className="size-4" />
          <span className="ml-1">Reset</span>
        </ToolButton>
      </div>
    </div>
  );
}

function ToolButton({ title, onClick, children }: { title: string; onClick: () => void; children: ReactNode }) {
  return (
    <button
      type="button"
      title={title}
      aria-label={title}
      onClick={onClick}
      className="inline-flex items-center rounded-md px-2 py-1.5 text-ink-300 hover:bg-ink-800 hover:text-ink-100"
    >
      {children}
    </button>
  );
}

function Slider({
  icon,
  label,
  value,
  onChange,
}: {
  icon: ReactNode;
  label: string;
  value: number;
  onChange: (v: number) => void;
}) {
  return (
    <label className="flex items-center gap-2" title={label}>
      <span className="flex items-center gap-1 text-ink-400">
        {icon}
        {label}
      </span>
      <input
        type="range"
        min={30}
        max={250}
        value={value}
        onChange={(e) => onChange(Number(e.target.value))}
        onDoubleClick={() => onChange(100)}
        className="w-24"
        aria-label={label}
      />
      <span className="w-9 font-mono text-ink-400">{value}%</span>
    </label>
  );
}
