import { useEffect, useRef, useState } from "react";
import {
  ChevronLeft,
  ChevronRight,
  Expand,
  ExternalLink,
  Maximize2,
  Minimize2,
  Play,
  Radio,
  Search,
  Square,
  Tv,
} from "lucide-react";
import type {
  LiveCategory,
  LiveChannel,
  LiveListResponse,
  LiveStreamDetailsResponse,
} from "@/lib/types";
import { cn, coverProxyUrl } from "@/lib/utils";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardFooter,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Separator } from "@/components/ui/separator";
import { Skeleton } from "@/components/ui/skeleton";

const PAGE_SIZE = 36;

function ChannelLogo({ url, name }: { url?: string | null; name: string }) {
  const [failed, setFailed] = useState(false);
  const src = coverProxyUrl(url);

  return (
    <div className="flex size-12 shrink-0 items-center justify-center overflow-hidden rounded-md border bg-muted text-muted-foreground">
      {src && !failed ? (
        <img
          src={src}
          alt={name}
          loading="lazy"
          decoding="async"
          onError={() => setFailed(true)}
          className="h-full w-full object-contain p-0.5"
        />
      ) : (
        <Tv className="size-5 opacity-50" />
      )}
    </div>
  );
}

export function LiveBrowser({
  activeChannelId,
  onSelectChannel,
  onClearChannel,
  theaterMode,
  onToggleTheater,
  refreshKey = 0,
}: {
  activeChannelId: string | null;
  onSelectChannel: (channelId: string) => void;
  onClearChannel: () => void;
  theaterMode?: boolean;
  onToggleTheater?: () => void;
  refreshKey?: number;
}) {
  const videoRef = useRef<HTMLVideoElement | null>(null);
  const [categories, setCategories] = useState<LiveCategory[]>([]);
  const [selectedCategory, setSelectedCategory] = useState<string>("ALL");
  const [catSearch, setCatSearch] = useState("");

  const [searchInput, setSearchInput] = useState("");
  const [search, setSearch] = useState("");
  const [offset, setOffset] = useState(0);

  const [listData, setListData] = useState<LiveListResponse | null>(null);
  const [listLoading, setListLoading] = useState(false);
  const [listError, setListError] = useState<string | null>(null);

  const [playerDetails, setPlayerDetails] =
    useState<LiveStreamDetailsResponse | null>(null);
  const [selectedStreamIdx, setSelectedStreamIdx] = useState(0);
  const [playerLoading, setPlayerLoading] = useState(false);
  const [playerError, setPlayerError] = useState<string | null>(null);
  const [localExpanded, setLocalExpanded] = useState(false);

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

  // Debounce channel search
  useEffect(() => {
    const t = window.setTimeout(() => {
      setSearch(searchInput.trim());
      setOffset(0);
    }, 300);
    return () => window.clearTimeout(t);
  }, [searchInput]);

  const [isMobile, setIsMobile] = useState<boolean>(() =>
    typeof window !== "undefined"
      ? window.matchMedia("(max-width: 767px)").matches
      : false
  );

  useEffect(() => {
    const mq = window.matchMedia("(max-width: 767px)");
    const onChange = (e: MediaQueryListEvent) => setIsMobile(e.matches);
    setIsMobile(mq.matches);
    mq.addEventListener("change", onChange);
    return () => mq.removeEventListener("change", onChange);
  }, []);

  // Load live categories (and reload when lock state changes)
  useEffect(() => {
    let cancelled = false;
    fetch("/api/live/categories")
      .then(async (res) => {
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        return (await res.json()) as { categories: LiveCategory[] };
      })
      .then((payload) => {
        if (!cancelled) {
          const nextCats = payload.categories ?? [];
          setCategories(nextCats);
          if (
            selectedCategory.toUpperCase() !== "ALL" &&
            !nextCats.some(
              (c) => c.name.toLowerCase() === selectedCategory.toLowerCase()
            )
          ) {
            setSelectedCategory("ALL");
            setOffset(0);
          }
        }
      })
      .catch(() => {
        if (!cancelled) setCategories([]);
      });
    return () => {
      cancelled = true;
    };
  }, [refreshKey]);

  // Load channels list
  useEffect(() => {
    let cancelled = false;
    setListLoading(true);
    setListError(null);

    const params = new URLSearchParams();
    params.set("limit", String(PAGE_SIZE));
    params.set("offset", String(offset));
    const effectiveCategory = isMobile ? "ALL" : selectedCategory;
    if (effectiveCategory && effectiveCategory.toUpperCase() !== "ALL") {
      params.set("category", effectiveCategory);
    }
    if (search) params.set("search", search);

    fetch(`/api/live?${params.toString()}`)
      .then(async (res) => {
        const body = (await res.json().catch(() => ({}))) as LiveListResponse & {
          error?: string;
        };
        if (!res.ok) throw new Error(body.error || `HTTP ${res.status}`);
        return body;
      })
      .then((payload) => {
        if (!cancelled) setListData(payload);
      })
      .catch((err) => {
        if (!cancelled) {
          setListError(err instanceof Error ? err.message : String(err));
          setListData(null);
        }
      })
      .finally(() => {
        if (!cancelled) setListLoading(false);
      });

    return () => {
      cancelled = true;
    };
  }, [selectedCategory, isMobile, search, offset, refreshKey]);

  // Load active channel stream tokens
  useEffect(() => {
    if (!activeChannelId) {
      setPlayerDetails(null);
      setPlayerError(null);
      setSelectedStreamIdx(0);
      return;
    }

    let cancelled = false;
    setPlayerLoading(true);
    setPlayerError(null);
    setPlayerDetails(null);
    setSelectedStreamIdx(0);

    fetch(`/api/live/${encodeURIComponent(activeChannelId)}`)
      .then(async (res) => {
        const body = (await res
          .json()
          .catch(() => ({}))) as LiveStreamDetailsResponse & { error?: string };
        if (!res.ok) throw new Error(body.error || `HTTP ${res.status}`);
        return body;
      })
      .then((details) => {
        if (!cancelled) setPlayerDetails(details);
      })
      .catch((err) => {
        if (!cancelled) {
          setPlayerError(err instanceof Error ? err.message : String(err));
        }
      })
      .finally(() => {
        if (!cancelled) setPlayerLoading(false);
      });

    return () => {
      cancelled = true;
    };
  }, [activeChannelId]);

  const activeStream = playerDetails?.streams[selectedStreamIdx] ?? null;
  const filteredCategories = categories.filter((c) => {
    if (!catSearch.trim()) return true;
    return c.name.toLowerCase().includes(catSearch.trim().toLowerCase());
  });

  const total = listData?.total ?? 0;
  const pageStart = total === 0 ? 0 : offset + 1;
  const pageEnd = Math.min(offset + PAGE_SIZE, total);

  function iconUrlFor(ch: LiveChannel): string | null | undefined {
    return ch.cover_url || ch.stream_icon;
  }

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="flex items-center gap-2 text-2xl font-semibold tracking-tight">
            <Radio className="size-5 text-muted-foreground" />
            Live Channels
          </h1>
        </div>
      </div>

      {/* Embedded Live Player */}
      {(activeChannelId || playerLoading || playerError) && (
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
            <div className="flex min-w-0 items-center gap-3">
              {playerDetails && (
                <ChannelLogo
                  url={playerDetails.cover_url}
                  name={playerDetails.name}
                />
              )}
              <div className="min-w-0">
                <CardTitle className="flex items-center gap-2 truncate text-base">
                  <Badge variant="destructive" className="gap-1">
                    <span className="size-1.5 rounded-full bg-current animate-pulse" />
                    LIVE
                  </Badge>
                  <span className="truncate">
                    {playerDetails?.name ?? `Channel ${activeChannelId}`}
                  </span>
                </CardTitle>
                {activeStream && (
                  <CardDescription className="font-mono text-xs">
                    token: {activeStream.token}
                  </CardDescription>
                )}
              </div>
            </div>

            <div className="flex flex-wrap items-center gap-1.5">
              {playerDetails && playerDetails.streams.length > 1 && (
                <div className="flex flex-wrap gap-1">
                  {playerDetails.streams.map((s, idx) => (
                    <Button
                      key={s.token}
                      size="sm"
                      variant={idx === selectedStreamIdx ? "default" : "outline"}
                      className="h-7 text-xs"
                      onClick={() => setSelectedStreamIdx(idx)}
                    >
                      Stream {idx + 1}
                    </Button>
                  ))}
                </div>
              )}
              <Button
                size="sm"
                variant={expanded ? "default" : "outline"}
                className="h-7"
                onClick={toggleExpanded}
                title={expanded ? "Exit theater mode (Esc)" : "Theater mode"}
              >
                {expanded ? (
                  <Minimize2 className="size-3.5" />
                ) : (
                  <Maximize2 className="size-3.5" />
                )}
                {expanded ? "Exit Theater" : "Theater"}
              </Button>
              <Button
                size="sm"
                variant="outline"
                className="h-7"
                onClick={requestFullScreen}
                title="Full screen"
              >
                <Expand className="size-3.5" />
              </Button>
              {activeStream && (
                <Button asChild size="sm" variant="outline" className="h-7">
                  <a
                    href={`${activeStream.preview_url}&next=${encodeURIComponent("/app/#/live")}`}
                  >
                    Watch
                    <ExternalLink className="size-3" />
                  </a>
                </Button>
              )}
              <Button
                size="sm"
                variant="destructive"
                className="h-7"
                onClick={onClearChannel}
              >
                <Square className="size-3" />
                Stop
              </Button>
            </div>
          </CardHeader>

          <CardContent className={cn(expanded && "px-0 pb-3")}>
            {playerError ? (
              <Alert variant="destructive" className={cn(expanded && "mx-4 w-auto")}>
                <div>
                  <AlertTitle>Stream error</AlertTitle>
                  <AlertDescription>{playerError}</AlertDescription>
                </div>
              </Alert>
            ) : playerLoading || !activeStream ? (
              <Skeleton className="aspect-video w-full rounded-lg" />
            ) : (
              <video
                ref={videoRef}
                key={activeStream.token}
                controls
                autoPlay
                playsInline
                className={cn(
                  "w-full bg-black",
                  expanded
                    ? "max-h-[calc(100vh-11rem)] rounded-none"
                    : "max-h-[55vh] rounded-lg"
                )}
              >
                <source src={activeStream.stream_url} type="video/mp4" />
                Your browser does not support HTML5 video playback.
              </video>
            )}
          </CardContent>
        </Card>
      )}

      {/* Search & Category Filters */}
      <div className="space-y-3">
        <div className="flex flex-wrap items-center gap-3">
          <div className="relative min-w-[220px] flex-1">
            <Search className="pointer-events-none absolute top-2.5 left-2.5 size-4 text-muted-foreground" />
            <Input
              type="search"
              value={searchInput}
              onChange={(e) => setSearchInput(e.target.value)}
              placeholder="Search live channels..."
              className="pl-8"
            />
          </div>
          <Input
            type="search"
            value={catSearch}
            onChange={(e) => setCatSearch(e.target.value)}
            placeholder="Filter categories..."
            className="hidden h-9 w-full text-xs md:block md:w-52"
          />
        </div>

        {filteredCategories.length > 0 && (
          <div className="hidden max-h-32 flex-wrap gap-1.5 overflow-y-auto pr-1 md:flex">
            {filteredCategories.map((cat) => {
              const selected =
                selectedCategory.toLowerCase() === cat.name.toLowerCase();
              return (
                <Button
                  key={`${cat.id}:${cat.name}`}
                  size="sm"
                  variant={selected ? "default" : "outline"}
                  className="h-7 rounded-full px-2.5 text-xs"
                  onClick={() => {
                    setSelectedCategory(cat.name);
                    setOffset(0);
                  }}
                >
                  {cat.name}
                </Button>
              );
            })}
          </div>
        )}
      </div>

      <Separator />

      {listError && (
        <Alert variant="destructive">
          <div>
            <AlertTitle>Failed to load channels</AlertTitle>
            <AlertDescription>{listError}</AlertDescription>
          </div>
        </Alert>
      )}

      {listLoading ? (
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3">
          {Array.from({ length: 6 }).map((_, i) => (
            <Card key={i}>
              <CardHeader className="flex-row items-center gap-3">
                <Skeleton className="size-12 shrink-0 rounded-md" />
                <div className="flex-1 space-y-2">
                  <Skeleton className="h-4 w-3/4" />
                  <Skeleton className="h-3 w-1/2" />
                </div>
              </CardHeader>
            </Card>
          ))}
        </div>
      ) : listData && listData.items.length === 0 ? (
        <Card>
          <CardContent className="py-10 text-center text-sm text-muted-foreground">
            No live channels match your filter.
          </CardContent>
        </Card>
      ) : (
        listData && (
          <div className="space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-muted-foreground">
              <span>
                Showing <strong className="text-foreground">{pageStart}</strong>
                –<strong className="text-foreground">{pageEnd}</strong> of{" "}
                <strong className="text-foreground">{total}</strong> channels
              </span>
              {total > PAGE_SIZE && (
                <div className="flex items-center gap-1.5">
                  <Button
                    size="sm"
                    variant="outline"
                    className="h-7 px-2"
                    disabled={offset === 0}
                    onClick={() => setOffset(Math.max(0, offset - PAGE_SIZE))}
                  >
                    <ChevronLeft className="size-3.5" />
                    Prev
                  </Button>
                  <Button
                    size="sm"
                    variant="outline"
                    className="h-7 px-2"
                    disabled={offset + PAGE_SIZE >= total}
                    onClick={() => setOffset(offset + PAGE_SIZE)}
                  >
                    Next
                    <ChevronRight className="size-3.5" />
                  </Button>
                </div>
              )}
            </div>

            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3">
              {listData.items.map((ch) => {
                const isPlaying = activeChannelId === ch.id;
                const catLabel = ch.category || ch.category_name;
                return (
                  <Card
                    key={ch.id}
                    role="button"
                    tabIndex={0}
                    onClick={() => onSelectChannel(ch.id)}
                    onKeyDown={(e) => {
                      if (e.key === "Enter" || e.key === " ") {
                        e.preventDefault();
                        onSelectChannel(ch.id);
                      }
                    }}
                    className={cn(
                      "cursor-pointer justify-between transition-colors hover:border-ring/60 hover:bg-accent/30",
                      isPlaying && "border-primary"
                    )}
                  >
                    <CardHeader className="flex-row items-center gap-3 pb-2">
                      <ChannelLogo url={iconUrlFor(ch)} name={ch.name} />
                      <div className="min-w-0 flex-1">
                        <CardTitle className="line-clamp-2 text-sm leading-snug">
                          {ch.name}
                        </CardTitle>
                        {catLabel && (
                          <CardDescription className="truncate text-xs">
                            {catLabel}
                          </CardDescription>
                        )}
                      </div>
                    </CardHeader>
                    <CardFooter className="justify-between border-t pt-3">
                      <span className="font-mono text-[11px] text-muted-foreground">
                        id: {ch.id}
                      </span>
                      <Button
                        size="sm"
                        variant={isPlaying ? "secondary" : "default"}
                        className="h-7"
                        onClick={() => onSelectChannel(ch.id)}
                      >
                        <Play className="size-3" />
                        {isPlaying ? "Watching" : "Watch"}
                      </Button>
                    </CardFooter>
                  </Card>
                );
              })}
            </div>
          </div>
        )
      )}
    </div>
  );
}
