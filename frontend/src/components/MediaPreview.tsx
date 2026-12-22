import { useEffect, useRef, useState } from "react";
import {
  ArrowLeft,
  Expand,
  Maximize2,
  Minimize2,
  Play,
} from "lucide-react";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { cn } from "@/lib/utils";

interface MediaInfoResponse {
  rel_path?: string;
  token?: string;
  filename: string;
  ext: string;
  has_ffmpeg: boolean;
  will_transcode: boolean;
  mode?: "direct" | "remux" | "transcode";
  audio_codec?: string | null;
  audio_channels?: number | null;
  duration_sec: number | null;
}

function fmtTime(sec: number): string {
  const sTotal = Math.max(0, Math.floor(sec || 0));
  const h = Math.floor(sTotal / 3600);
  const m = Math.floor((sTotal % 3600) / 60);
  const s = sTotal % 60;
  const mm = h > 0 ? String(m).padStart(2, "0") : String(m);
  const ss = String(s).padStart(2, "0");
  return h > 0 ? `${h}:${mm}:${ss}` : `${mm}:${ss}`;
}

export function MediaPreview({
  relPath,
  streamToken,
  title,
  nextHash,
  onBack,
  theaterMode,
  onToggleTheater,
}: {
  relPath?: string | null;
  streamToken?: string | null;
  title?: string | null;
  nextHash: string;
  onBack: (targetHash: string) => void;
  theaterMode?: boolean;
  onToggleTheater?: () => void;
}) {
  const isRemote = Boolean(streamToken && !relPath);
  const videoRef = useRef<HTMLVideoElement | null>(null);
  const [info, setInfo] = useState<MediaInfoResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [transcodeOverride, setTranscodeOverride] = useState<"auto" | "1" | "0">(
    "auto"
  );
  const [baseOffset, setBaseOffset] = useState(0);
  const [currentTime, setCurrentTime] = useState(0);
  const [draggingValue, setDraggingValue] = useState<number | null>(null);
  const [localExpanded, setLocalExpanded] = useState(false);
  const [streamKey, setStreamKey] = useState(0);
  const [autoRetried, setAutoRetried] = useState(false);
  const [autoRetryNote, setAutoRetryNote] = useState<string | null>(null);

  const expanded = theaterMode ?? localExpanded;
  const toggleExpanded =
    onToggleTheater ?? (() => setLocalExpanded((e) => !e));

  function requestFullScreen() {
    const el = videoRef.current;
    if (!el) return;
    if (document.fullscreenElement) {
      document.exitFullscreen().catch(() => {});
    } else if (el.requestFullscreen) {
      el.requestFullscreen().catch(() => {});
    }
  }

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setError(null);
    setBaseOffset(0);
    setCurrentTime(0);

    const params = new URLSearchParams();
    if (isRemote && streamToken) {
      params.set("token", streamToken);
    } else if (relPath) {
      params.set("path", relPath);
    }
    if (transcodeOverride !== "auto") {
      params.set("transcode", transcodeOverride);
    }

    const infoUrl = isRemote
      ? `/api/streams/info?${params.toString()}`
      : `/api/media/info?${params.toString()}`;

    fetch(infoUrl)
      .then(async (res) => {
        const body = (await res.json().catch(() => ({}))) as MediaInfoResponse & {
          error?: string;
        };
        if (!res.ok) throw new Error(body.error || `HTTP ${res.status}`);
        return body;
      })
      .then((payload) => {
        if (!cancelled) {
          setInfo(payload);
          setStreamKey((k) => k + 1);
        }
      })
      .catch((err) => {
        if (!cancelled) {
          setError(err instanceof Error ? err.message : String(err));
          setInfo(null);
        }
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });

    return () => {
      cancelled = true;
    };
  }, [relPath, streamToken, isRemote, transcodeOverride]);

  useEffect(() => {
    setAutoRetried(false);
    setAutoRetryNote(null);
    setTranscodeOverride("auto");
  }, [relPath, streamToken]);

  const willTranscode = Boolean(info?.will_transcode);
  const playbackMode =
    info?.mode ?? (willTranscode ? "transcode" : "direct");
  const modeLabel =
    playbackMode === "remux"
      ? "Remux (Copy Audio)"
      : playbackMode === "transcode"
        ? "AAC Transcode"
        : "Direct Stream";
  const duration = info?.duration_sec ?? null;

  function triggerAudioFallback(reason: string) {
    if (isRemote || autoRetried || !info?.has_ffmpeg) return;
    if (playbackMode === "transcode") return;
    setAutoRetried(true);
    setAutoRetryNote(reason);
    setTranscodeOverride("1");
  }
  const displayPos =
    draggingValue !== null ? draggingValue : baseOffset + currentTime;

  const streamParams = new URLSearchParams();
  if (isRemote && streamToken) {
    streamParams.set("token", streamToken);
  } else if (relPath) {
    streamParams.set("path", relPath);
  }
  if (transcodeOverride !== "auto") {
    streamParams.set("transcode", transcodeOverride);
  }
  if ((willTranscode || isRemote) && baseOffset > 0) {
    streamParams.set("start", baseOffset.toFixed(1));
  }
  const streamUrl = isRemote
    ? `/live/stream?${streamParams.toString()}`
    : `/media/stream?${streamParams.toString()}`;

  function seekTo(targetSec: number) {
    let next = Math.max(0, targetSec);
    if (duration && duration > 1) {
      next = Math.min(duration - 1, next);
    }
    setBaseOffset(next);
    setCurrentTime(0);
    setDraggingValue(null);
    setStreamKey((k) => k + 1);
  }

  function jump(delta: number) {
    seekTo(baseOffset + currentTime + delta);
  }

  const displayTitle = title || info?.filename || relPath || "Stream";
  const displaySub = relPath || (streamToken ? `token: ${streamToken}` : "");

  return (
    <div className={cn("space-y-4", expanded && "space-y-2")}>
      <div
        className={cn(
          "flex flex-wrap items-center justify-between gap-2",
          expanded && "px-4"
        )}
      >
        <Button variant="outline" size="sm" onClick={() => onBack(nextHash)}>
          <ArrowLeft />
          Back
        </Button>
        <div className="flex flex-wrap items-center gap-1.5">
          {info?.has_ffmpeg && (
            <Button
              variant="outline"
              size="sm"
              className="h-8"
              onClick={() =>
                setTranscodeOverride(willTranscode ? "0" : "1")
              }
            >
              {willTranscode
                ? isRemote
                  ? "Copy Audio"
                  : "Switch to Direct Stream"
                : "Enable AAC Transcode"}
            </Button>
          )}
          <Button
            variant={expanded ? "default" : "outline"}
            size="sm"
            className="h-8"
            onClick={toggleExpanded}
            title={expanded ? "Exit theater mode (Esc)" : "Theater mode"}
          >
            {expanded ? (
              <Minimize2 className="size-3.5" />
            ) : (
              <Maximize2 className="size-3.5" />
            )}
            {expanded ? "Exit Theater" : "Theater Mode"}
          </Button>
          <Button
            variant="outline"
            size="sm"
            className="h-8"
            onClick={requestFullScreen}
            title="Full screen"
          >
            <Expand className="size-3.5" />
            Full Screen
          </Button>
        </div>
      </div>

      {error && (
        <Alert variant="destructive" className={cn(expanded && "mx-4 w-auto")}>
          <div>
            <AlertTitle>Playback error</AlertTitle>
            <AlertDescription>{error}</AlertDescription>
          </div>
        </Alert>
      )}

      <Card
        className={cn(
          expanded && "rounded-none border-x-0 bg-black text-zinc-100"
        )}
      >
        <CardHeader
          className={cn(
            "flex-row flex-wrap items-center justify-between gap-2 pb-2",
            expanded && "px-4 py-3"
          )}
        >
          <div className="min-w-0">
            <CardTitle className="flex items-center gap-2 truncate text-base">
              <Play className="size-4 text-muted-foreground" />
              <span className="truncate">{displayTitle}</span>
            </CardTitle>
            {autoRetryNote ? (
              <CardDescription className={cn("truncate text-xs", expanded && "text-amber-300")}>
                {autoRetryNote}
              </CardDescription>
            ) : displaySub ? (
              <CardDescription
                className={cn(
                  "truncate font-mono text-xs",
                  expanded && "text-zinc-400"
                )}
              >
                {displaySub}
              </CardDescription>
            ) : null}
          </div>
          {info && (
            <Badge
              variant={
                playbackMode === "transcode"
                  ? "info"
                  : playbackMode === "remux"
                    ? "success"
                    : "secondary"
              }
            >
              {modeLabel}
            </Badge>
          )}
        </CardHeader>

        <CardContent className={cn("space-y-3", expanded && "px-0 pb-3")}>
          {loading ? (
            <Skeleton className="aspect-video w-full rounded-lg" />
          ) : (
            <>
              <video
                ref={videoRef}
                key={streamKey}
                controls
                autoPlay
                playsInline
                preload="metadata"
                onError={() =>
                  triggerAudioFallback(
                    "Auto-switched to AAC transcode (playback error)"
                  )
                }
                onTimeUpdate={(e) => {
                  const vid = e.currentTarget as HTMLVideoElement & {
                    webkitAudioDecodedByteCount?: number;
                    mozHasAudio?: boolean;
                  };
                  const t = vid.currentTime || 0;
                  setCurrentTime(t);
                  if (t >= 2 && playbackMode !== "transcode") {
                    const silentChrome =
                      typeof vid.webkitAudioDecodedByteCount === "number" &&
                      vid.webkitAudioDecodedByteCount === 0;
                    const silentFirefox = vid.mozHasAudio === false;
                    if (silentChrome || silentFirefox) {
                      triggerAudioFallback(
                        "Auto-switched to AAC transcode (no decoded audio)"
                      );
                    }
                  }
                }}
                className={cn(
                  "w-full bg-black",
                  expanded
                    ? "max-h-[calc(100vh-11rem)] rounded-none"
                    : "max-h-[62vh] rounded-lg"
                )}
              >
                <source src={streamUrl} type="video/mp4" />
                Your browser does not support HTML5 video playback.
              </video>

              {willTranscode && (
                <div
                  className={cn(
                    "flex flex-wrap items-center gap-2",
                    expanded && "px-4"
                  )}
                >
                  <Button
                    size="sm"
                    variant="outline"
                    className="h-7 px-2 text-xs"
                    onClick={() => jump(-300)}
                  >
                    -5m
                  </Button>
                  <Button
                    size="sm"
                    variant="outline"
                    className="h-7 px-2 text-xs"
                    onClick={() => jump(-30)}
                  >
                    -30s
                  </Button>
                  {duration && duration > 0 && (
                    <input
                      type="range"
                      min={0}
                      max={Math.floor(duration)}
                      value={Math.min(Math.floor(duration), Math.floor(displayPos))}
                      step={1}
                      onChange={(e) => setDraggingValue(Number(e.target.value))}
                      onMouseUp={(e) => seekTo(Number(e.currentTarget.value))}
                      onTouchEnd={(e) => seekTo(Number(e.currentTarget.value))}
                      onKeyUp={(e) => seekTo(Number(e.currentTarget.value))}
                      className="min-w-[140px] flex-1 accent-primary"
                    />
                  )}
                  <span className="min-w-[90px] text-center font-mono text-xs text-muted-foreground">
                    {fmtTime(displayPos)}
                    {duration ? ` / ${fmtTime(duration)}` : ""}
                  </span>
                  <Button
                    size="sm"
                    variant="outline"
                    className="h-7 px-2 text-xs"
                    onClick={() => jump(30)}
                  >
                    +30s
                  </Button>
                  <Button
                    size="sm"
                    variant="outline"
                    className="h-7 px-2 text-xs"
                    onClick={() => jump(300)}
                  >
                    +5m
                  </Button>
                </div>
              )}
            </>
          )}
        </CardContent>
      </Card>
    </div>
  );
}
