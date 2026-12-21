import { useEffect, useState } from "react";
import {
  ArrowLeft,
  Calendar,
  CheckCircle2,
  Clock,
  ExternalLink,
  Film,
  HardDrive,
  Library,
  Play,
  Search,
  Star,
  Tv,
} from "lucide-react";
import type {
  EpisodeItem,
  LibraryEpisodeSearchResponse,
  SearchItem,
  SearchResponse,
  ShowDetailsResponse,
  ShowEpisodesResponse,
} from "@/lib/types";
import { coverProxyUrl } from "@/lib/utils";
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
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";

type LibTypeFilter = "all" | "series" | "movie";
type SearchMode = "titles" | "episodes";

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
  const dims = size === "lg" ? "h-48 w-32" : "h-24 w-16";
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
  onSelect,
  onClearSelected,
}: {
  selected: LibraryRouteTarget | null;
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
    const legacyUrl = item?.in_library
      ? `/library/${encodeURIComponent(item.slug || selected.key)}`
      : `/item/${isSeries ? "series" : "vod"}/${encodeURIComponent(item?.id || selected.key)}`;

    return (
      <div className="space-y-5">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <Button variant="outline" size="sm" onClick={onClearSelected}>
            <ArrowLeft />
            Back to Library
          </Button>
          {item && (
            <div className="flex flex-wrap gap-2">
              {!isSeries && item.downloaded && item.rel_path && (
                <Button asChild size="sm">
                  <a
                    href={`/preview?path=${encodeURIComponent(item.rel_path)}&next=${encodeURIComponent(`/app/#/library/movie/${item.slug || selected.key}`)}`}
                  >
                    <Play />
                    Preview Movie
                  </a>
                </Button>
              )}
              <Button asChild variant="outline" size="sm">
                <a href={legacyUrl}>
                  Open in Legacy UI
                  <ExternalLink />
                </a>
              </Button>
            </div>
          )}
        </div>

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
              <Card>
                <CardContent className="flex flex-col gap-5 p-6 sm:flex-row">
                  <Poster
                    url={item.cover_url}
                    alt={item.name}
                    isSeries={isSeries}
                    size="lg"
                  />
                  <div className="min-w-0 flex-1 space-y-2.5">
                    <div className="flex flex-wrap items-start justify-between gap-2">
                      <h1 className="text-2xl font-semibold tracking-tight">
                        {item.name}
                      </h1>
                      <div className="flex flex-wrap gap-1.5">
                        <Badge variant={isSeries ? "info" : "secondary"}>
                          {isSeries ? "Series" : "Movie"}
                        </Badge>
                        {item.in_library && (
                          <Badge variant="success">In Library</Badge>
                        )}
                        {item.downloaded ? (
                          <Badge variant="success" className="gap-1">
                            <HardDrive className="size-3" />
                            {isSeries
                              ? `${item.local_count ?? 0} Downloaded`
                              : "Downloaded"}
                          </Badge>
                        ) : (
                          <Badge variant="outline">Not downloaded</Badge>
                        )}
                      </div>
                    </div>

                    <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-muted-foreground">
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
                      <p className="text-sm leading-relaxed text-muted-foreground">
                        {item.plot}
                      </p>
                    )}

                    <div className="space-y-1 pt-1 text-xs text-muted-foreground">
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
                </CardContent>
              </Card>

              {isSeries && detailShow && (
                <div className="space-y-4">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <h2 className="text-lg font-semibold tracking-tight">
                      Episodes
                    </h2>
                    {detailShow.seasons.length > 0 && (
                      <Tabs
                        value={String(activeSeason ?? "")}
                        onValueChange={(v) => setActiveSeason(Number(v))}
                      >
                        <TabsList className="h-auto flex-wrap">
                          {detailShow.seasons.map((s) => (
                            <TabsTrigger key={s} value={String(s)}>
                              Season {s}
                            </TabsTrigger>
                          ))}
                        </TabsList>
                      </Tabs>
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
                          <CardHeader className="flex-row items-start justify-between gap-2 pb-2">
                            <div className="min-w-0">
                              <CardTitle className="text-sm font-semibold">
                                <span className="mr-2 font-mono text-xs text-muted-foreground">
                                  S{pad2(ep.season_num)}E{pad2(ep.episode_num)}
                                </span>
                                {ep.title}
                              </CardTitle>
                            </div>
                            <div className="flex shrink-0 items-center gap-2 text-xs text-muted-foreground">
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
                              {ep.downloaded ? (
                                <Badge variant="success" className="gap-1">
                                  <CheckCircle2 className="size-3" />
                                  Downloaded
                                </Badge>
                              ) : (
                                <Badge variant="outline" className="text-[11px]">
                                  Not downloaded
                                </Badge>
                              )}
                              {ep.downloaded && ep.rel_path && (
                                <Button asChild size="sm" className="h-6 px-2 text-xs">
                                  <a
                                    href={`/preview?path=${encodeURIComponent(ep.rel_path)}&next=${encodeURIComponent(`/app/#/library/series/${detailShow.slug}?season=${ep.season_num}`)}`}
                                  >
                                    <Play className="size-3" />
                                    Preview
                                  </a>
                                </Button>
                              )}
                            </div>
                          </CardHeader>
                          {ep.plot && (
                            <CardContent className="pt-0 pb-4">
                              <p className="text-xs text-muted-foreground">
                                {ep.plot}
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
    <div className="space-y-5">
      <div>
        <h1 className="flex items-center gap-2 text-2xl font-semibold tracking-tight">
          <Library className="size-5 text-muted-foreground" />
          Media Library
        </h1>
        <p className="mt-0.5 text-sm text-muted-foreground">
          Browse bookmarked shows, movies, and episodes via{" "}
          <code className="rounded bg-muted px-1 py-0.5 text-xs">
            /api/shows/*
          </code>
          ,{" "}
          <code className="rounded bg-muted px-1 py-0.5 text-xs">
            /api/movies/*
          </code>
          , and{" "}
          <code className="rounded bg-muted px-1 py-0.5 text-xs">
            /api/library/episodes/search
          </code>
          .
        </p>
      </div>

      <div className="flex flex-wrap items-center gap-3">
        <Tabs
          value={searchMode}
          onValueChange={(v) => {
            setSearchMode(v as SearchMode);
            setQueryInput("");
            setQuery("");
          }}
        >
          <TabsList>
            <TabsTrigger value="titles">Titles</TabsTrigger>
            <TabsTrigger value="episodes">Episode Search</TabsTrigger>
          </TabsList>
        </Tabs>

        <div className="relative min-w-[200px] flex-1">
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
            <Tabs
              value={typeFilter}
              onValueChange={(v) => setTypeFilter(v as LibTypeFilter)}
            >
              <TabsList>
                <TabsTrigger value="all">All</TabsTrigger>
                <TabsTrigger value="series">TV Shows</TabsTrigger>
                <TabsTrigger value="movie">Movies</TabsTrigger>
              </TabsList>
            </Tabs>
            <Button
              variant={downloadedOnly ? "default" : "outline"}
              size="sm"
              className="h-9"
              onClick={() => setDownloadedOnly((d) => !d)}
            >
              <HardDrive />
              Downloaded Only
            </Button>
          </>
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

      {searchMode === "episodes" ? (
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
                    className="transition-colors hover:border-ring/50"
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
                          {hit.plot}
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
                    className="justify-between transition-colors hover:border-ring/50"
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
                          {item.plot}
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
