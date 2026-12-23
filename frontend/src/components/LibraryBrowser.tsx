import { useEffect, useState } from "react";
import {
  ArrowLeft,
  BookmarkMinus,
  BookmarkPlus,
  Calendar,
  Clock,
  Download,
  Film,
  FolderInput,
  HardDrive,
  Library,
  Play,
  Search,
  Star,
  Trash2,
  Tv,
} from "lucide-react";
import type {
  EpisodeItem,
  LibraryEpisodeSearchResponse,
  OrphansResponse,
  SearchItem,
  SearchResponse,
  ShowDetailsResponse,
  ShowEpisodesResponse,
} from "@/lib/types";
import { coverProxyUrl, stripHtml } from "@/lib/utils";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
  AlertDialogTrigger,
} from "@/components/ui/alert-dialog";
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
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";

type LibTypeFilter = "all" | "series" | "movie";
type SearchMode = "titles" | "episodes" | "orphans";

function pad2(n: number): string {
  return String(n).padStart(2, "0");
}

function Poster({
  url,
  alt,
  isSeries,
  size = "sm",
}: {
  url?: string | null;
  alt: string;
  isSeries: boolean;
  size?: "sm" | "lg";
}) {
  const [failed, setFailed] = useState(false);
  const dims =
    size === "lg" ? "h-28 w-[75px] md:h-48 md:w-32" : "h-24 w-16";
  const src = coverProxyUrl(url);

  return (
    <div
      className={`flex ${dims} shrink-0 items-center justify-center overflow-hidden rounded-md border bg-muted text-muted-foreground`}
    >
      {src && !failed ? (
        <img
          src={src}
          alt={alt}
          loading="lazy"
          decoding="async"
          onError={() => setFailed(true)}
          className="h-full w-full object-cover"
        />
      ) : isSeries ? (
        <Tv className={size === "lg" ? "size-10 opacity-40" : "size-6 opacity-50"} />
      ) : (
        <Film className={size === "lg" ? "size-10 opacity-40" : "size-6 opacity-50"} />
      )}
    </div>
  );
}

export interface LibraryRouteTarget {
  contentType: "series" | "movie";
  key: string;
  season?: number | null;
}

export function LibraryBrowser({
  selected,
  refreshKey = 0,
  backLabel = "Library",
  onSelect,
  onClearSelected,
}: {
  selected: LibraryRouteTarget | null;
  refreshKey?: number;
  backLabel?: string;
  onSelect: (target: LibraryRouteTarget) => void;
  onClearSelected: () => void;
}) {
  const [typeFilter, setTypeFilter] = useState<LibTypeFilter>("all");
  const [downloadedOnly, setDownloadedOnly] = useState(false);
  const [searchMode, setSearchMode] = useState<SearchMode>("titles");
  const [queryInput, setQueryInput] = useState("");
  const [query, setQuery] = useState("");

  const [libData, setLibData] = useState<SearchResponse | null>(null);
  const [epSearchData, setEpSearchData] =
    useState<LibraryEpisodeSearchResponse | null>(null);
  const [orphansData, setOrphansData] = useState<OrphansResponse | null>(null);
  const [orphansBusy, setOrphansBusy] = useState<string | null>(null);
  const [orphansRefresh, setOrphansRefresh] = useState(0);
  const [listLoading, setListLoading] = useState(false);
  const [listError, setListError] = useState<string | null>(null);

  // Detail state
  const [detailShow, setDetailShow] = useState<ShowDetailsResponse | null>(
    null
  );
  const [detailMovie, setDetailMovie] = useState<SearchItem | null>(null);
  const [episodes, setEpisodes] = useState<EpisodeItem[]>([]);
  const [activeSeason, setActiveSeason] = useState<number | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [epLoading, setEpLoading] = useState(false);
  const [detailError, setDetailError] = useState<string | null>(null);
  const [actionMsg, setActionMsg] = useState<string | null>(null);
  const [actionBusy, setActionBusy] = useState<string | null>(null);

  async function startStream(
    contentType: "series" | "vod",
    itemId: string,
    title: string,
    nextHash: string,
    season?: number,
    episode?: number,
    busyKey?: string
  ) {
    setActionMsg(null);
    setDetailError(null);
    setActionBusy(busyKey ?? `stream:${itemId}`);
    try {
      const qs = new URLSearchParams({ type: contentType, id: itemId });
      if (season != null) qs.set("season", String(season));
      if (episode != null) qs.set("episode", String(episode));
      const linkRes = await fetch(`/api/links?${qs.toString()}`);
      const linkBody = (await linkRes.json().catch(() => ({}))) as {
        links?: { token: string; slug_filename: string }[];
        error?: string;
      };
      if (!linkRes.ok || !linkBody.links?.length) {
        throw new Error(linkBody.error || "No stream links available");
      }
      const chosen = linkBody.links[0];
      const previewParams = new URLSearchParams({
        token: chosen.token,
        title,
        next: nextHash,
      });
      window.location.hash = `#/preview?${previewParams.toString()}`;
    } catch (err) {
      setDetailError(err instanceof Error ? err.message : String(err));
    } finally {
      setActionBusy(null);
    }
  }

  async function queueDownload(
    contentType: "series" | "vod",
    itemId: string,
    season?: number,
    episode?: number,
    busyKey?: string
  ) {
    setActionMsg(null);
    setDetailError(null);
    setActionBusy(busyKey ?? itemId);
    try {
      const qs = new URLSearchParams({ type: contentType, id: itemId });
      if (season != null) qs.set("season", String(season));
      if (episode != null) qs.set("episode", String(episode));
      const linkRes = await fetch(`/api/links?${qs.toString()}`);
      const linkBody = (await linkRes.json().catch(() => ({}))) as {
        links?: { token: string; slug_filename: string }[];
        error?: string;
      };
      if (!linkRes.ok || !linkBody.links?.length) {
        throw new Error(linkBody.error || "No stream links available");
      }
      const chosen = linkBody.links[0];
      const dlRes = await fetch("/api/v1/downloads", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ token: chosen.token }),
      });
      const dlBody = (await dlRes.json().catch(() => ({}))) as {
        error?: string;
        slug_filename?: string;
      };
      if (!dlRes.ok) throw new Error(dlBody.error || `HTTP ${dlRes.status}`);
      setActionMsg(`Queued download: ${dlBody.slug_filename || chosen.slug_filename}`);
    } catch (err) {
      setDetailError(err instanceof Error ? err.message : String(err));
    } finally {
      setActionBusy(null);
    }
  }

  async function queueSeasonDownload(showId: string, seasonNum: number) {
    const missing = episodes.filter((ep) => !ep.downloaded && Boolean(ep.id));
    if (!missing.length) {
      setActionMsg(
        `No downloadable missing episodes available for Season ${seasonNum}.`
      );
      return;
    }
    setActionMsg(null);
    setDetailError(null);
    setActionBusy(`season:${seasonNum}`);
    let queued = 0;
    let failed = 0;
    try {
      for (const ep of missing) {
        try {
          const qs = new URLSearchParams({
            type: "series",
            id: showId,
            season: String(ep.season_num),
            episode: String(ep.episode_num),
          });
          const linkRes = await fetch(`/api/links?${qs.toString()}`);
          const linkBody = (await linkRes.json().catch(() => ({}))) as {
            links?: { token: string }[];
          };
          if (!linkRes.ok || !linkBody.links?.length) {
            failed += 1;
            continue;
          }
          const dlRes = await fetch("/api/v1/downloads", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ token: linkBody.links[0].token }),
          });
          if (dlRes.ok) queued += 1;
          else failed += 1;
        } catch {
          failed += 1;
        }
      }
      setActionMsg(
        failed > 0
          ? `Queued ${queued} episode(s) for Season ${seasonNum} (${failed} failed).`
          : `Queued ${queued} episode(s) for Season ${seasonNum}.`
      );
    } finally {
      setActionBusy(null);
    }
  }

  async function deleteMediaFile(
    itemSlug: string,
    isSeries: boolean,
    ep?: EpisodeItem
  ) {
    setDetailError(null);
    setActionMsg(null);
    const key = ep ? `del:${ep.season_num}:${ep.episode_num}` : `del:${itemSlug}`;
    setActionBusy(key);
    try {
      const res = await fetch(`/api/media/${encodeURIComponent(itemSlug)}`, {
        method: "DELETE",
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      if (isSeries && ep) {
        setEpisodes((prev) =>
          prev.map((e) =>
            e.season_num === ep.season_num && e.episode_num === ep.episode_num
              ? { ...e, downloaded: false, rel_path: null }
              : e
          )
        );
        setDetailShow((prev) =>
          prev
            ? {
                ...prev,
                local_count: Math.max(0, (prev.local_count ?? 1) - 1),
                downloaded: Math.max(0, (prev.local_count ?? 1) - 1) > 0,
              }
            : prev
        );
      } else {
        setDetailMovie((prev) =>
          prev
            ? { ...prev, downloaded: false, local_count: 0, rel_path: null }
            : prev
        );
      }
      setActionMsg(`Deleted local file for ${itemSlug}.`);
    } catch (err) {
      setDetailError(err instanceof Error ? err.message : String(err));
    } finally {
      setActionBusy(null);
    }
  }

  async function toggleBookmark(item: SearchItem, isSeries: boolean) {
    setDetailError(null);
    setActionMsg(null);
    setActionBusy("bookmark");
    try {
      if (item.in_library) {
        const res = await fetch(
          `/api/library/${encodeURIComponent(item.slug || selected!.key)}`,
          { method: "DELETE" }
        );
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        if (isSeries) {
          setDetailShow((prev) => (prev ? { ...prev, in_library: false } : prev));
        } else {
          setDetailMovie((prev) => (prev ? { ...prev, in_library: false } : prev));
        }
        setActionMsg("Removed from Media Library.");
      } else {
        const res = await fetch("/api/library/bookmark", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            content_type: isSeries ? "series" : "vod",
            item_id: item.id,
          }),
        });
        const body = (await res.json().catch(() => ({}))) as { error?: string };
        if (!res.ok) throw new Error(body.error || `HTTP ${res.status}`);
        if (isSeries) {
          setDetailShow((prev) => (prev ? { ...prev, in_library: true } : prev));
        } else {
          setDetailMovie((prev) => (prev ? { ...prev, in_library: true } : prev));
        }
        setActionMsg("Added to Media Library.");
      }
    } catch (err) {
      setDetailError(err instanceof Error ? err.message : String(err));
    } finally {
      setActionBusy(null);
    }
  }

  async function runOrphanAction(
    url: string,
    body?: Record<string, string>,
    busyKey?: string
  ) {
    setListError(null);
    setOrphansBusy(busyKey ?? url);
    try {
      const res = await fetch(url, {
        method: "POST",
        headers: body ? { "Content-Type": "application/json" } : undefined,
        body: body ? JSON.stringify(body) : undefined,
      });
      const data = (await res.json().catch(() => ({}))) as { error?: string };
      if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
      setOrphansRefresh((n) => n + 1);
    } catch (err) {
      setListError(err instanceof Error ? err.message : String(err));
    } finally {
      setOrphansBusy(null);
    }
  }

  useEffect(() => {
    const t = window.setTimeout(() => setQuery(queryInput.trim()), 250);
    return () => window.clearTimeout(t);
  }, [queryInput]);

  // Fetch library list (titles mode)
  useEffect(() => {
    if (selected || searchMode !== "titles") return;
    let cancelled = false;
    setListLoading(true);
    setListError(null);

    const params = new URLSearchParams();
    params.set("in_library", "true");
    params.set("type", typeFilter);
    params.set("limit", "200");
    if (query) params.set("q", query);

    fetch(`/api/search?${params.toString()}`)
      .then(async (res) => {
        const body = (await res.json().catch(() => ({}))) as SearchResponse & {
          error?: string;
        };
        if (!res.ok) throw new Error(body.error || `HTTP ${res.status}`);
        return body;
      })
      .then((payload) => {
        if (!cancelled) setLibData(payload);
      })
      .catch((err) => {
        if (!cancelled) {
          setListError(err instanceof Error ? err.message : String(err));
          setLibData(null);
        }
      })
      .finally(() => {
        if (!cancelled) setListLoading(false);
      });

    return () => {
      cancelled = true;
    };
  }, [selected, searchMode, typeFilter, query]);

  // Silent background refresh when other tabs mutate library items or files.
  useEffect(() => {
    if (refreshKey <= 0 || searchMode !== "titles") return;
    let cancelled = false;

    const params = new URLSearchParams();
    params.set("in_library", "true");
    params.set("type", typeFilter);
    params.set("limit", "200");
    if (query) params.set("q", query);

    fetch(`/api/search?${params.toString()}`)
      .then(async (res) => {
        if (!res.ok) return null;
        return (await res.json()) as SearchResponse;
      })
      .then((payload) => {
        if (!cancelled && payload) setLibData(payload);
      })
      .catch(() => {
        // Ignore transient background refresh errors
      });

    return () => {
      cancelled = true;
    };
  }, [refreshKey, searchMode, typeFilter, query]);

  // Fetch episode search across library
  useEffect(() => {
    if (selected || searchMode !== "episodes") return;
    if (query.length < 2) {
      setEpSearchData(null);
      setListError(null);
      setListLoading(false);
      return;
    }

    let cancelled = false;
    setListLoading(true);
    setListError(null);

    const params = new URLSearchParams();
    params.set("q", query);
    params.set("limit", "60");

    fetch(`/api/library/episodes/search?${params.toString()}`)
      .then(async (res) => {
        const body = (await res
          .json()
          .catch(() => ({}))) as LibraryEpisodeSearchResponse & {
          error?: string;
        };
        if (!res.ok) throw new Error(body.error || `HTTP ${res.status}`);
        return body;
      })
      .then((payload) => {
        if (!cancelled) setEpSearchData(payload);
      })
      .catch((err) => {
        if (!cancelled) {
          setListError(err instanceof Error ? err.message : String(err));
          setEpSearchData(null);
        }
      })
      .finally(() => {
        if (!cancelled) setListLoading(false);
      });

    return () => {
      cancelled = true;
    };
  }, [selected, searchMode, query]);

  // Fetch orphaned media files
  useEffect(() => {
    if (selected || searchMode !== "orphans") return;
    let cancelled = false;
    setListLoading(true);
    setListError(null);

    fetch("/api/orphans")
      .then(async (res) => {
        const body = (await res.json().catch(() => ({}))) as OrphansResponse & {
          error?: string;
        };
        if (!res.ok) throw new Error(body.error || `HTTP ${res.status}`);
        return body;
      })
      .then((payload) => {
        if (!cancelled) setOrphansData(payload);
      })
      .catch((err) => {
        if (!cancelled) {
          setListError(err instanceof Error ? err.message : String(err));
          setOrphansData(null);
        }
      })
      .finally(() => {
        if (!cancelled) setListLoading(false);
      });

    return () => {
      cancelled = true;
    };
  }, [selected, searchMode, orphansRefresh]);

  // Fetch selected show or movie details
  useEffect(() => {
    if (!selected) {
      setDetailShow(null);
      setDetailMovie(null);
      setEpisodes([]);
      setDetailError(null);
      return;
    }

    let cancelled = false;
    setDetailLoading(true);
    setDetailError(null);
    setDetailShow(null);
    setDetailMovie(null);
    setEpisodes([]);

    if (selected.contentType === "series") {
      fetch(`/api/shows/${encodeURIComponent(selected.key)}`)
        .then(async (res) => {
          const body = (await res
            .json()
            .catch(() => ({}))) as ShowDetailsResponse & { error?: string };
          if (!res.ok) throw new Error(body.error || `HTTP ${res.status}`);
          return body;
        })
        .then((show) => {
          if (cancelled) return;
          setDetailShow(show);
          const initialSeason =
            selected.season && show.seasons.includes(selected.season)
              ? selected.season
              : (show.seasons[0] ?? null);
          setActiveSeason(initialSeason);
        })
        .catch((err) => {
          if (!cancelled) {
            setDetailError(err instanceof Error ? err.message : String(err));
          }
        })
        .finally(() => {
          if (!cancelled) setDetailLoading(false);
        });
    } else {
      fetch(`/api/movies/${encodeURIComponent(selected.key)}`)
        .then(async (res) => {
          const body = (await res.json().catch(() => ({}))) as SearchItem & {
            error?: string;
          };
          if (!res.ok) throw new Error(body.error || `HTTP ${res.status}`);
          return body;
        })
        .then((movie) => {
          if (!cancelled) setDetailMovie(movie);
        })
        .catch((err) => {
          if (!cancelled) {
            setDetailError(err instanceof Error ? err.message : String(err));
          }
        })
        .finally(() => {
          if (!cancelled) setDetailLoading(false);
        });
    }

    return () => {
      cancelled = true;
    };
  }, [selected]);

  // Fetch episodes for active season
  useEffect(() => {
    if (!selected || selected.contentType !== "series" || !detailShow) return;
    if (activeSeason === null) return;

    let cancelled = false;
    setEpLoading(true);

    fetch(
      `/api/shows/${encodeURIComponent(selected.key)}/episodes?season=${activeSeason}`
    )
      .then(async (res) => {
        const body = (await res
          .json()
          .catch(() => ({}))) as ShowEpisodesResponse & { error?: string };
        if (!res.ok) throw new Error(body.error || `HTTP ${res.status}`);
        return body;
      })
      .then((payload) => {
        if (!cancelled) setEpisodes(payload.episodes ?? []);
      })
      .catch(() => {
        if (!cancelled) setEpisodes([]);
      })
      .finally(() => {
        if (!cancelled) setEpLoading(false);
      });

    return () => {
      cancelled = true;
    };
  }, [selected, detailShow, activeSeason]);

  // Detail View
  if (selected) {
    const item = detailShow ?? detailMovie;
    const isSeries = selected.contentType === "series";

    return (
      <div className="space-y-3 md:space-y-5">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <Button
            variant="outline"
            size="sm"
            className="h-8 gap-1 px-2.5 md:px-3"
            onClick={onClearSelected}
          >
            <ArrowLeft className="size-3.5 md:size-4" />
            <span>
              Back<span className="hidden md:inline"> to {backLabel}</span>
            </span>
          </Button>
          {item && (
            <div className="flex flex-wrap gap-1.5 md:gap-2">
              <Button
                variant={item.in_library ? "outline" : "secondary"}
                size="sm"
                className="h-8 gap-1 px-2.5 md:px-3"
                disabled={actionBusy === "bookmark"}
                onClick={() => toggleBookmark(item, isSeries)}
              >
                {item.in_library ? (
                  <BookmarkMinus className="size-3.5 md:size-4" />
                ) : (
                  <BookmarkPlus className="size-3.5 md:size-4" />
                )}
                <span>
                  {item.in_library ? "Remove" : "Add"}
                  <span className="hidden md:inline">
                    {item.in_library ? " from Library" : " to Library"}
                  </span>
                </span>
              </Button>
              {!isSeries && item.id && !item.downloaded && (
                <>
                  <Button
                    size="sm"
                    variant="secondary"
                    className="h-8 gap-1 px-2.5 md:px-3"
                    disabled={actionBusy === `stream:movie:${item.id}`}
                    onClick={() =>
                      startStream(
                        "vod",
                        item.id,
                        item.name,
                        `#/library/movie/${item.slug || selected.key}`,
                        undefined,
                        undefined,
                        `stream:movie:${item.id}`
                      )
                    }
                  >
                    <Play className="size-3.5 md:size-4" />
                    <span>Stream</span>
                  </Button>
                  <Button
                    size="sm"
                    className="h-8 gap-1 px-2.5 md:px-3"
                    disabled={actionBusy === `movie:${item.id}`}
                    onClick={() =>
                      queueDownload("vod", item.id, undefined, undefined, `movie:${item.id}`)
                    }
                  >
                    <Download className="size-3.5 md:size-4" />
                    <span>
                      Download<span className="hidden md:inline"> Movie</span>
                    </span>
                  </Button>
                </>
              )}
              {!isSeries && item.downloaded && item.rel_path && (
                <>
                  <Button asChild size="sm" className="h-8 gap-1 px-2.5 md:px-3">
                    <a
                      href={`#/preview?path=${encodeURIComponent(item.rel_path)}&next=${encodeURIComponent(`#/library/movie/${item.slug || selected.key}`)}`}
                    >
                      <Play className="size-3.5 md:size-4" />
                      <span>
                        Watch<span className="hidden md:inline"> Movie</span>
                      </span>
                    </a>
                  </Button>
                  <AlertDialog>
                    <AlertDialogTrigger asChild>
                      <Button
                        size="sm"
                        variant="destructive"
                        className="h-8 gap-1 px-2.5 md:px-3"
                        disabled={actionBusy === `del:${item.slug}`}
                      >
                        <Trash2 className="size-3.5 md:size-4" />
                        <span>
                          Delete<span className="hidden md:inline"> File</span>
                        </span>
                      </Button>
                    </AlertDialogTrigger>
                    <AlertDialogContent>
                      <AlertDialogHeader>
                        <AlertDialogTitle>Delete movie file?</AlertDialogTitle>
                        <AlertDialogDescription>
                          Permanently delete the local file for{" "}
                          <strong>{item.name}</strong> from disk?
                        </AlertDialogDescription>
                      </AlertDialogHeader>
                      <AlertDialogFooter>
                        <AlertDialogCancel>Cancel</AlertDialogCancel>
                        <AlertDialogAction
                          onClick={() => deleteMediaFile(item.slug, false)}
                        >
                          Delete File
                        </AlertDialogAction>
                      </AlertDialogFooter>
                    </AlertDialogContent>
                  </AlertDialog>
                </>
              )}
            </div>
          )}
        </div>

        <Separator />

        {actionMsg && (
          <Alert>
            <div>
              <AlertTitle>{actionMsg}</AlertTitle>
            </div>
            <Button asChild size="sm" variant="outline" className="h-7">
              <a href="#/downloads">View Downloads</a>
            </Button>
          </Alert>
        )}

        {detailError && (
          <Alert variant="destructive">
            <div>
              <AlertTitle>Failed to load details</AlertTitle>
              <AlertDescription>{detailError}</AlertDescription>
            </div>
          </Alert>
        )}

        {detailLoading ? (
          <Card>
            <CardContent className="flex gap-4 p-6">
              <Skeleton className="h-48 w-32 shrink-0" />
              <div className="flex-1 space-y-3">
                <Skeleton className="h-7 w-1/2" />
                <Skeleton className="h-4 w-1/3" />
                <Skeleton className="h-20 w-full" />
              </div>
            </CardContent>
          </Card>
        ) : (
          item && (
            <>
              <Card className="border-0 bg-transparent shadow-none">
                <CardContent className="space-y-3 p-0 md:flex md:gap-5 md:space-y-0">
                  <div className="flex items-start gap-3.5 md:contents">
                    <Poster
                      url={item.cover_url}
                      alt={item.name}
                      isSeries={isSeries}
                      size="lg"
                    />
                    <div className="min-w-0 flex-1 space-y-2 md:space-y-2.5">
                      <div className="flex flex-wrap items-start justify-between gap-1.5 md:gap-2">
                        <h1 className="text-lg font-semibold leading-tight tracking-tight md:text-2xl">
                          {item.name}
                        </h1>
                        <div className="flex flex-wrap gap-1.5">
                          <Badge variant={isSeries ? "info" : "secondary"}>
                            {isSeries ? "Series" : "Movie"}
                          </Badge>
                          {item.in_library && (
                            <Badge variant="success">In Library</Badge>
                          )}
                          {!item.downloaded && !item.id && (
                            <Badge variant="outline" className="text-muted-foreground">
                              Not available for streaming
                            </Badge>
                          )}
                        </div>
                      </div>

                      <div className="flex flex-wrap items-center gap-x-2.5 gap-y-1 text-xs text-muted-foreground md:gap-x-3">
                        {item.category && <span>{item.category}</span>}
                        {item.release_date && (
                          <span className="inline-flex items-center gap-1">
                            <Calendar className="size-3" />
                            {item.release_date}
                          </span>
                        )}
                        {item.rating && Number(item.rating) > 0 && (
                          <span className="inline-flex items-center gap-0.5">
                            <Star className="size-3 fill-amber-400 text-amber-400" />
                            {item.rating}
                          </span>
                        )}
                        {detailShow && (
                          <span>
                            {detailShow.season_count} season
                            {detailShow.season_count === 1 ? "" : "s"} &middot;{" "}
                            {detailShow.episode_count} episodes
                          </span>
                        )}
                      </div>

                      {item.plot && (
                        <p className="hidden text-sm leading-relaxed text-muted-foreground md:block">
                          {stripHtml(item.plot)}
                        </p>
                      )}

                      <div className="hidden space-y-1 pt-1 text-xs text-muted-foreground md:block">
                        {item.genre && (
                          <div>
                            <span className="font-medium text-foreground">
                              Genre:
                            </span>{" "}
                            {item.genre}
                          </div>
                        )}
                        {item.director && (
                          <div>
                            <span className="font-medium text-foreground">
                              Director:
                            </span>{" "}
                            {item.director}
                          </div>
                        )}
                        {item.cast && (
                          <div>
                            <span className="font-medium text-foreground">
                              Cast:
                            </span>{" "}
                            {item.cast}
                          </div>
                        )}
                      </div>
                    </div>
                  </div>

                  {item.plot && (
                    <p className="text-sm leading-relaxed text-muted-foreground md:hidden">
                      {stripHtml(item.plot)}
                    </p>
                  )}

                  {(item.genre || item.director || item.cast) && (
                    <div className="space-y-1 text-xs text-muted-foreground md:hidden">
                      {item.genre && (
                        <div>
                          <span className="font-medium text-foreground">
                            Genre:
                          </span>{" "}
                          {item.genre}
                        </div>
                      )}
                      {item.director && (
                        <div>
                          <span className="font-medium text-foreground">
                            Director:
                          </span>{" "}
                          {item.director}
                        </div>
                      )}
                      {item.cast && (
                        <div>
                          <span className="font-medium text-foreground">
                            Cast:
                          </span>{" "}
                          {item.cast}
                        </div>
                      )}
                    </div>
                  )}
                </CardContent>
              </Card>

              {isSeries && detailShow && (
                <div className="space-y-4">
                  <Separator />
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex flex-wrap items-center gap-2">
                      <h2 className="text-lg font-semibold tracking-tight">
                        Episodes
                      </h2>
                      {detailShow.id &&
                        activeSeason !== null &&
                        episodes.some((ep) => !ep.downloaded && Boolean(ep.id)) && (() => {
                          const downloadableCount = episodes.filter(
                            (ep) => !ep.downloaded && Boolean(ep.id)
                          ).length;
                          return (
                            <AlertDialog>
                              <AlertDialogTrigger asChild>
                                <Button
                                  size="sm"
                                  variant="secondary"
                                  className="h-7 text-xs"
                                  disabled={actionBusy === `season:${activeSeason}`}
                                >
                                  <Download className="size-3.5" />
                                  {actionBusy === `season:${activeSeason}`
                                    ? "Queueing..."
                                    : `Download Season ${activeSeason} (${downloadableCount})`}
                                </Button>
                              </AlertDialogTrigger>
                              <AlertDialogContent>
                                <AlertDialogHeader>
                                  <AlertDialogTitle>
                                    Download Season {activeSeason}?
                                  </AlertDialogTitle>
                                  <AlertDialogDescription>
                                    Queue {downloadableCount} missing episode
                                    {downloadableCount === 1 ? "" : "s"} of{" "}
                                    <strong>{detailShow.name}</strong> (Season{" "}
                                    {activeSeason}) for download?
                                  </AlertDialogDescription>
                                </AlertDialogHeader>
                                <AlertDialogFooter>
                                  <AlertDialogCancel>Cancel</AlertDialogCancel>
                                  <AlertDialogAction
                                    onClick={() =>
                                      queueSeasonDownload(
                                        detailShow.id,
                                        activeSeason
                                      )
                                    }
                                  >
                                    Download {downloadableCount} Episode
                                    {downloadableCount === 1 ? "" : "s"}
                                  </AlertDialogAction>
                                </AlertDialogFooter>
                              </AlertDialogContent>
                            </AlertDialog>
                          );
                        })()}
                    </div>
                    {detailShow.seasons.length > 0 && (
                      <>
                        <select
                          aria-label="Select season"
                          value={String(activeSeason ?? "")}
                          onChange={(e) => setActiveSeason(Number(e.target.value))}
                          className="h-8 shrink-0 rounded-md border border-input bg-background px-2 text-xs shadow-xs outline-none focus-visible:border-ring focus-visible:ring-[3px] focus-visible:ring-ring/50 md:hidden"
                        >
                          {detailShow.seasons.map((s) => (
                            <option key={s} value={String(s)}>
                              Season {s}
                            </option>
                          ))}
                        </select>
                        <Tabs
                          value={String(activeSeason ?? "")}
                          onValueChange={(v) => setActiveSeason(Number(v))}
                          className="hidden md:block"
                        >
                          <TabsList className="h-auto flex-wrap">
                            {detailShow.seasons.map((s) => (
                              <TabsTrigger key={s} value={String(s)}>
                                Season {s}
                              </TabsTrigger>
                            ))}
                          </TabsList>
                        </Tabs>
                      </>
                    )}
                  </div>

                  {detailShow.seasons.length === 0 ? (
                    <Card>
                      <CardContent className="py-8 text-center text-sm text-muted-foreground">
                        No episode data available yet.
                      </CardContent>
                    </Card>
                  ) : epLoading ? (
                    <div className="grid gap-2.5">
                      {Array.from({ length: 4 }).map((_, i) => (
                        <Card key={i}>
                          <CardContent className="space-y-2 py-4">
                            <Skeleton className="h-4 w-1/3" />
                            <Skeleton className="h-3 w-3/4" />
                          </CardContent>
                        </Card>
                      ))}
                    </div>
                  ) : (
                    <div className="grid gap-2.5">
                      {episodes.map((ep) => (
                        <Card key={`${ep.season_num}:${ep.episode_num}`}>
                          <CardHeader className="flex-col items-stretch gap-2 pb-2 md:flex-row md:items-start md:justify-between">
                            <div className="min-w-0">
                              <CardTitle className="text-sm font-semibold">
                                <span className="mr-2 font-mono text-xs text-muted-foreground">
                                  S{pad2(ep.season_num)}E{pad2(ep.episode_num)}
                                </span>
                                {ep.title}
                              </CardTitle>
                            </div>
                            <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground md:shrink-0">
                              {ep.air_date && <span>{ep.air_date}</span>}
                              {ep.duration && (
                                <span className="inline-flex items-center gap-0.5">
                                  <Clock className="size-3" />
                                  {ep.duration}
                                </span>
                              )}
                              {ep.rating && Number(ep.rating) > 0 && (
                                <span className="inline-flex items-center gap-0.5">
                                  <Star className="size-3 fill-amber-400 text-amber-400" />
                                  {ep.rating}
                                </span>
                              )}
                              {!ep.downloaded && !ep.id && (
                                <Badge
                                  variant="outline"
                                  className="text-[11px] text-muted-foreground"
                                >
                                  Not available
                                </Badge>
                              )}
                              {ep.downloaded && ep.rel_path && (
                                <>
                                  <Button asChild size="sm" className="h-6 px-2 text-xs">
                                    <a
                                      href={`#/preview?path=${encodeURIComponent(ep.rel_path)}&next=${encodeURIComponent(`#/library/series/${detailShow.slug}?season=${ep.season_num}`)}`}
                                    >
                                      <Play className="size-3" />
                                      Watch
                                    </a>
                                  </Button>
                                  <AlertDialog>
                                    <AlertDialogTrigger asChild>
                                      <Button
                                        size="sm"
                                        variant="destructive"
                                        className="h-6 px-2 text-xs"
                                        disabled={
                                          actionBusy ===
                                          `del:${ep.season_num}:${ep.episode_num}`
                                        }
                                      >
                                        <Trash2 className="size-3" />
                                        Delete
                                      </Button>
                                    </AlertDialogTrigger>
                                    <AlertDialogContent>
                                      <AlertDialogHeader>
                                        <AlertDialogTitle>
                                          Delete episode file?
                                        </AlertDialogTitle>
                                        <AlertDialogDescription>
                                          Permanently delete{" "}
                                          <code className="rounded bg-muted px-1 py-0.5 text-xs">
                                            {`${detailShow.slug}_s${pad2(ep.season_num)}e${pad2(ep.episode_num)}`}
                                          </code>{" "}
                                          from disk?
                                        </AlertDialogDescription>
                                      </AlertDialogHeader>
                                      <AlertDialogFooter>
                                        <AlertDialogCancel>Cancel</AlertDialogCancel>
                                        <AlertDialogAction
                                          onClick={() =>
                                            deleteMediaFile(
                                              `${detailShow.slug}_s${pad2(ep.season_num)}e${pad2(ep.episode_num)}`,
                                              true,
                                              ep
                                            )
                                          }
                                        >
                                          Delete
                                        </AlertDialogAction>
                                      </AlertDialogFooter>
                                    </AlertDialogContent>
                                  </AlertDialog>
                                </>
                              )}
                              {detailShow.id && !ep.downloaded && ep.id && (
                                <>
                                  <Button
                                    size="sm"
                                    variant="secondary"
                                    className="h-6 px-2 text-xs"
                                    disabled={
                                      actionBusy ===
                                      `stream:${ep.season_num}:${ep.episode_num}`
                                    }
                                    onClick={() =>
                                      startStream(
                                        "series",
                                        detailShow.id,
                                        `${detailShow.name} S${pad2(ep.season_num)}E${pad2(ep.episode_num)} — ${ep.title}`,
                                        `#/library/series/${detailShow.slug}?season=${ep.season_num}`,
                                        ep.season_num,
                                        ep.episode_num,
                                        `stream:${ep.season_num}:${ep.episode_num}`
                                      )
                                    }
                                  >
                                    <Play className="size-3" />
                                    Stream
                                  </Button>
                                  <Button
                                    size="sm"
                                    variant="outline"
                                    className="h-6 px-2 text-xs"
                                    disabled={
                                      actionBusy ===
                                      `ep:${ep.season_num}:${ep.episode_num}`
                                    }
                                    onClick={() =>
                                      queueDownload(
                                        "series",
                                        detailShow.id,
                                        ep.season_num,
                                        ep.episode_num,
                                        `ep:${ep.season_num}:${ep.episode_num}`
                                      )
                                    }
                                  >
                                    <Download className="size-3" />
                                    Download
                                  </Button>
                                </>
                              )}
                            </div>
                          </CardHeader>
                          {ep.plot && (
                            <CardContent className="pt-0 pb-4">
                              <p className="text-xs text-muted-foreground">
                                {stripHtml(ep.plot)}
                              </p>
                            </CardContent>
                          )}
                        </Card>
                      ))}
                    </div>
                  )}
                </div>
              )}
            </>
          )
        )}
      </div>
    );
  }

  // Library List View
  return (
    <div className="space-y-3 md:space-y-5">
      <div>
        <h1 className="flex items-center gap-2 text-2xl font-semibold tracking-tight">
          <Library className="size-5 text-muted-foreground" />
          Media Library
        </h1>
      </div>

      <div className="flex flex-wrap items-center gap-2 md:gap-3">
        <Tabs
          value={searchMode}
          onValueChange={(v) => {
            setSearchMode(v as SearchMode);
            setQueryInput("");
            setQuery("");
          }}
          className="hidden md:block"
        >
          <TabsList>
            <TabsTrigger value="titles">Titles</TabsTrigger>
            <TabsTrigger value="episodes">Episode Search</TabsTrigger>
            <TabsTrigger value="orphans">Orphans</TabsTrigger>
          </TabsList>
        </Tabs>

        {searchMode !== "orphans" && (
          <div className="flex w-full min-w-0 flex-1 flex-nowrap items-center gap-2">
            <div className="relative min-w-0 flex-1">
              <Search className="pointer-events-none absolute top-2.5 left-2.5 size-4 text-muted-foreground" />
              <Input
                type="search"
                value={queryInput}
                onChange={(e) => setQueryInput(e.target.value)}
                placeholder={
                  searchMode === "episodes"
                    ? "Search episode titles or plots (min 2 chars)..."
                    : "Filter library titles..."
                }
                className="pl-8"
              />
            </div>

            {searchMode === "titles" && (
              <>
                <select
                  aria-label="Filter library type"
                  value={typeFilter}
                  onChange={(e) => setTypeFilter(e.target.value as LibTypeFilter)}
                  className="h-9 shrink-0 rounded-md border border-input bg-background px-2 text-sm shadow-xs outline-none focus-visible:border-ring focus-visible:ring-[3px] focus-visible:ring-ring/50"
                >
                  <option value="all">All</option>
                  <option value="series">TV Shows</option>
                  <option value="movie">Movies</option>
                </select>
                <Button
                  variant={downloadedOnly ? "default" : "outline"}
                  size="sm"
                  className="h-9 shrink-0 px-2.5 md:px-3"
                  onClick={() => setDownloadedOnly((d) => !d)}
                  aria-label="Downloaded Only"
                  title="Downloaded Only"
                >
                  <HardDrive />
                  <span className="hidden md:inline">Downloaded Only</span>
                </Button>
              </>
            )}
          </div>
        )}
      </div>

      <Separator />

      {listError && (
        <Alert variant="destructive">
          <div>
            <AlertTitle>Library error</AlertTitle>
            <AlertDescription>{listError}</AlertDescription>
          </div>
        </Alert>
      )}

      {searchMode === "orphans" ? (
        listLoading ? (
          <div className="grid gap-2.5">
            {Array.from({ length: 3 }).map((_, i) => (
              <Card key={i}>
                <CardContent className="space-y-2 py-4">
                  <Skeleton className="h-4 w-1/2" />
                  <Skeleton className="h-3 w-1/3" />
                </CardContent>
              </Card>
            ))}
          </div>
        ) : !orphansData || orphansData.items.length === 0 ? (
          <Card>
            <CardContent className="py-10 text-center">
              <HardDrive className="mx-auto mb-2 size-8 text-muted-foreground/50" />
              <p className="text-sm font-medium">No orphaned files</p>
              <p className="mt-1 text-xs text-muted-foreground">
                Every downloaded file is linked to your Media Library.
              </p>
            </CardContent>
          </Card>
        ) : (
          <div className="space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span className="text-xs text-muted-foreground">
                <strong className="text-foreground">
                  {orphansData.total}
                </strong>{" "}
                orphaned file{orphansData.total === 1 ? "" : "s"}
              </span>
              <div className="flex flex-wrap gap-2">
                <Button
                  size="sm"
                  variant="secondary"
                  className="h-7 text-xs"
                  disabled={orphansBusy !== null}
                  onClick={() => runOrphanAction("/api/orphans/bookmark-all")}
                >
                  <FolderInput className="size-3.5" />
                  Import All Valid
                </Button>
                <AlertDialog>
                  <AlertDialogTrigger asChild>
                    <Button
                      size="sm"
                      variant="destructive"
                      className="h-7 text-xs"
                      disabled={orphansBusy !== null}
                    >
                      <Trash2 className="size-3.5" />
                      Delete Invalid
                    </Button>
                  </AlertDialogTrigger>
                  <AlertDialogContent>
                    <AlertDialogHeader>
                      <AlertDialogTitle>Delete invalid orphans?</AlertDialogTitle>
                      <AlertDialogDescription>
                        This permanently deletes all non-importable orphaned files
                        from disk.
                      </AlertDialogDescription>
                    </AlertDialogHeader>
                    <AlertDialogFooter>
                      <AlertDialogCancel>Cancel</AlertDialogCancel>
                      <AlertDialogAction
                        onClick={() =>
                          runOrphanAction("/api/orphans/delete-invalid")
                        }
                      >
                        Delete Invalid
                      </AlertDialogAction>
                    </AlertDialogFooter>
                  </AlertDialogContent>
                </AlertDialog>
              </div>
            </div>

            <div className="grid gap-2.5">
              {orphansData.items.map((o) => (
                <Card key={o.rel_path}>
                  <CardHeader className="flex-row flex-wrap items-start justify-between gap-2 pb-2">
                    <div className="min-w-0">
                      <CardTitle className="break-all font-mono text-xs">
                        {o.rel_path}
                      </CardTitle>
                      <CardDescription className="mt-1 text-xs">
                        {o.can_import
                          ? `Detected: ${o.guessed_type || o.content_type || "media"} → ${o.proposed_rel_path || o.show_slug}`
                          : o.reason || "Unrecognized filename"}
                      </CardDescription>
                    </div>
                    <Badge variant={o.can_import ? "success" : "warning"}>
                      {o.can_import ? "Importable" : "Invalid"}
                    </Badge>
                  </CardHeader>
                  <CardFooter className="flex-wrap gap-2 pt-0 pb-4">
                    <Button asChild size="sm" variant="outline" className="h-7 text-xs">
                      <a
                        href={`#/preview?path=${encodeURIComponent(o.rel_path)}&next=${encodeURIComponent("#/library")}`}
                      >
                        <Play className="size-3" />
                        Watch
                      </a>
                    </Button>
                    {o.can_import && (
                      <Button
                        size="sm"
                        className="h-7 text-xs"
                        disabled={orphansBusy === o.rel_path}
                        onClick={() =>
                          runOrphanAction(
                            "/api/orphans/bookmark",
                            { rel_path: o.rel_path },
                            o.rel_path
                          )
                        }
                      >
                        <FolderInput className="size-3" />
                        Import
                      </Button>
                    )}
                    <AlertDialog>
                      <AlertDialogTrigger asChild>
                        <Button
                          size="sm"
                          variant="destructive"
                          className="h-7 text-xs"
                          disabled={orphansBusy === o.rel_path}
                        >
                          <Trash2 className="size-3" />
                          Delete
                        </Button>
                      </AlertDialogTrigger>
                      <AlertDialogContent>
                        <AlertDialogHeader>
                          <AlertDialogTitle>Delete orphaned file?</AlertDialogTitle>
                          <AlertDialogDescription>
                            Permanently delete{" "}
                            <code className="rounded bg-muted px-1 py-0.5 text-xs">
                              {o.rel_path}
                            </code>{" "}
                            from disk?
                          </AlertDialogDescription>
                        </AlertDialogHeader>
                        <AlertDialogFooter>
                          <AlertDialogCancel>Cancel</AlertDialogCancel>
                          <AlertDialogAction
                            onClick={() =>
                              runOrphanAction(
                                "/api/orphans/delete",
                                { rel_path: o.rel_path },
                                o.rel_path
                              )
                            }
                          >
                            Delete
                          </AlertDialogAction>
                        </AlertDialogFooter>
                      </AlertDialogContent>
                    </AlertDialog>
                  </CardFooter>
                </Card>
              ))}
            </div>
          </div>
        )
      ) : searchMode === "episodes" ? (
        query.length < 2 ? (
          <Card>
            <CardContent className="py-12 text-center">
              <Search className="mx-auto mb-2 size-8 text-muted-foreground/50" />
              <p className="text-sm font-medium">Search library episodes</p>
              <p className="mt-1 text-xs text-muted-foreground">
                Type at least 2 characters to search across all bookmarked show
                episodes.
              </p>
            </CardContent>
          </Card>
        ) : listLoading ? (
          <div className="grid gap-2.5">
            {Array.from({ length: 4 }).map((_, i) => (
              <Card key={i}>
                <CardContent className="space-y-2 py-4">
                  <Skeleton className="h-4 w-1/3" />
                  <Skeleton className="h-3 w-3/4" />
                </CardContent>
              </Card>
            ))}
          </div>
        ) : epSearchData && epSearchData.items.length === 0 ? (
          <Card>
            <CardContent className="py-10 text-center text-sm text-muted-foreground">
              No matching episodes found for &ldquo;{query}&rdquo;.
            </CardContent>
          </Card>
        ) : (
          epSearchData && (
            <div className="grid gap-2.5">
              <div className="text-xs text-muted-foreground">
                Found <strong className="text-foreground">{epSearchData.total}</strong>{" "}
                episode{epSearchData.total === 1 ? "" : "s"}
              </div>
              {epSearchData.items.map((hit, idx) => {
                const showSlug = hit.show_slug || hit.slug || "";
                const showName = hit.show_name || hit.name || showSlug;
                return (
                  <Card
                    key={`${showSlug}:${hit.season_num}:${hit.episode_num}:${idx}`}
                    role={showSlug ? "button" : undefined}
                    tabIndex={showSlug ? 0 : undefined}
                    onClick={() => {
                      if (showSlug) {
                        onSelect({
                          contentType: "series",
                          key: showSlug,
                          season: hit.season_num,
                        });
                      }
                    }}
                    onKeyDown={(e) => {
                      if (showSlug && (e.key === "Enter" || e.key === " ")) {
                        e.preventDefault();
                        onSelect({
                          contentType: "series",
                          key: showSlug,
                          season: hit.season_num,
                        });
                      }
                    }}
                    className={
                      showSlug
                        ? "cursor-pointer transition-colors hover:border-ring/60 hover:bg-accent/30"
                        : "transition-colors hover:border-ring/50"
                    }
                  >
                    <CardHeader className="flex-row items-start justify-between gap-3 pb-2">
                      <div className="min-w-0">
                        <CardTitle className="text-sm">
                          <span className="mr-2 font-mono text-xs text-muted-foreground">
                            S{pad2(hit.season_num)}E{pad2(hit.episode_num)}
                          </span>
                          {hit.title}
                        </CardTitle>
                        <CardDescription className="mt-0.5 text-xs">
                          {showName}
                          {hit.air_date ? ` · ${hit.air_date}` : ""}
                        </CardDescription>
                      </div>
                      {showSlug && (
                        <Button
                          size="sm"
                          variant="outline"
                          className="h-7 shrink-0"
                          onClick={() =>
                            onSelect({
                              contentType: "series",
                              key: showSlug,
                              season: hit.season_num,
                            })
                          }
                        >
                          Open Season {hit.season_num}
                        </Button>
                      )}
                    </CardHeader>
                    {hit.plot && (
                      <CardContent className="pt-0 pb-4">
                        <p className="line-clamp-2 text-xs text-muted-foreground">
                          {stripHtml(hit.plot)}
                        </p>
                      </CardContent>
                    )}
                  </Card>
                );
              })}
            </div>
          )
        )
      ) : listLoading ? (
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3">
          {Array.from({ length: 6 }).map((_, i) => (
            <Card key={i}>
              <CardHeader>
                <Skeleton className="h-5 w-3/4" />
                <Skeleton className="h-3 w-1/2" />
              </CardHeader>
            </Card>
          ))}
        </div>
      ) : libData && libData.items.length === 0 ? (
        <Card>
          <CardContent className="py-10 text-center">
            <Library className="mx-auto mb-2 size-8 text-muted-foreground/50" />
            <p className="text-sm font-medium">No bookmarked items found</p>
            <p className="mt-1 text-xs text-muted-foreground">
              Add shows or movies from the Legacy UI or adjust your filter.
            </p>
          </CardContent>
        </Card>
      ) : (
        libData && (() => {
          const displayedItems = downloadedOnly
            ? libData.items.filter((it) => it.downloaded)
            : libData.items;
          return (
          <div className="space-y-3">
            <div className="text-xs text-muted-foreground">
              Showing{" "}
              <strong className="text-foreground">{displayedItems.length}</strong>{" "}
              of <strong className="text-foreground">{libData.total}</strong>{" "}
              library item{libData.total === 1 ? "" : "s"}
            </div>
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3">
              {displayedItems.map((item) => {
                const isSeries = item.content_type === "series";
                return (
                  <Card
                    key={`${item.content_type}:${item.slug}`}
                    role="button"
                    tabIndex={0}
                    onClick={() =>
                      onSelect({
                        contentType: isSeries ? "series" : "movie",
                        key: item.slug || item.id,
                      })
                    }
                    onKeyDown={(e) => {
                      if (e.key === "Enter" || e.key === " ") {
                        e.preventDefault();
                        onSelect({
                          contentType: isSeries ? "series" : "movie",
                          key: item.slug || item.id,
                        });
                      }
                    }}
                    className="cursor-pointer justify-between transition-colors hover:border-ring/60 hover:bg-accent/30"
                  >
                    <CardHeader className="pb-2">
                      <div className="flex items-start gap-3">
                        <Poster
                          url={item.cover_url}
                          alt={item.name}
                          isSeries={isSeries}
                        />
                        <div className="min-w-0 flex-1 space-y-1">
                          <div className="flex items-start justify-between gap-2">
                            <CardTitle className="line-clamp-2 text-base leading-snug">
                              {item.name}
                            </CardTitle>
                            <Badge variant={isSeries ? "info" : "secondary"}>
                              {isSeries ? "Series" : "Movie"}
                            </Badge>
                          </div>
                          <CardDescription className="flex flex-wrap items-center gap-x-2 text-xs">
                            {item.release_date && (
                              <span>{item.release_date}</span>
                            )}
                            {item.rating && Number(item.rating) > 0 && (
                              <span className="inline-flex items-center gap-0.5">
                                <Star className="size-3 fill-amber-400 text-amber-400" />
                                {item.rating}
                              </span>
                            )}
                          </CardDescription>
                        </div>
                      </div>
                    </CardHeader>
                    {item.plot && (
                      <CardContent className="pb-3">
                        <p className="line-clamp-2 text-xs text-muted-foreground">
                          {stripHtml(item.plot)}
                        </p>
                      </CardContent>
                    )}
                    <CardFooter className="justify-between border-t pt-3">
                      {item.downloaded ? (
                        <Badge variant="success" className="gap-1">
                          <HardDrive className="size-3" />
                          {isSeries
                            ? `${item.local_count ?? 0} ep${item.local_count === 1 ? "" : "s"}`
                            : "Downloaded"}
                        </Badge>
                      ) : (
                        <Badge variant="outline" className="text-[11px]">
                          Not downloaded
                        </Badge>
                      )}
                      <Button
                        size="sm"
                        variant="outline"
                        className="h-7"
                        onClick={() =>
                          onSelect({
                            contentType: isSeries ? "series" : "movie",
                            key: item.slug || item.id,
                          })
                        }
                      >
                        {isSeries ? "Episodes" : "Details"}
                      </Button>
                    </CardFooter>
                  </Card>
                );
              })}
            </div>
          </div>
          );
        })()
      )}
    </div>
  );
}
