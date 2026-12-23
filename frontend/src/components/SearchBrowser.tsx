import { useEffect, useState } from "react";
import {
  BookmarkPlus,
  ChevronLeft,
  ChevronRight,
  ExternalLink,
  Film,
  Library,
  Search,
  SlidersHorizontal,
  Star,
  Tv,
  X,
} from "lucide-react";
import type {
  FacetField,
  FacetListResponse,
  FacetValue,
  SearchItem,
  SearchResponse,
} from "@/lib/types";
import { coverProxyUrl, stripHtml } from "@/lib/utils";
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

type MediaTypeFilter = "all" | "series" | "movie";

const FACET_META: { field: FacetField; label: string; param: string }[] = [
  { field: "categories", label: "Categories", param: "category" },
  { field: "genres", label: "Genres", param: "genre" },
  { field: "directors", label: "Directors", param: "director" },
  { field: "cast", label: "Cast", param: "cast" },
  { field: "years", label: "Years", param: "year" },
];

const PAGE_SIZE = 24;

function PosterThumb({ item }: { item: SearchItem }) {
  const [failed, setFailed] = useState(false);
  const isSeries = item.content_type === "series";
  const src = coverProxyUrl(item.cover_url);
  const showImage = Boolean(src && !failed);

  return (
    <div className="flex h-24 w-16 shrink-0 items-center justify-center overflow-hidden rounded-md border bg-muted text-muted-foreground">
      {showImage ? (
        <img
          src={src}
          alt={item.name}
          loading="lazy"
          decoding="async"
          onError={() => setFailed(true)}
          className="h-full w-full object-cover"
        />
      ) : isSeries ? (
        <Tv className="size-6 opacity-50" />
      ) : (
        <Film className="size-6 opacity-50" />
      )}
    </div>
  );
}

import type { LibraryRouteTarget } from "@/components/LibraryBrowser";

export function SearchBrowser({
  onOpenItem,
  onLibraryChanged,
  refreshKey = 0,
}: {
  onOpenItem?: (target: LibraryRouteTarget) => void;
  onLibraryChanged?: () => void;
  refreshKey?: number;
} = {}) {
  const [mediaType, setMediaType] = useState<MediaTypeFilter>("all");
  const [inLibrary, setInLibrary] = useState(false);
  const [queryInput, setQueryInput] = useState("");
  const [query, setQuery] = useState("");
  const [filters, setFilters] = useState<Record<string, string>>({});
  const [offset, setOffset] = useState(0);

  const [facetsOpen, setFacetsOpen] = useState<boolean>(() =>
    typeof window !== "undefined"
      ? !window.matchMedia("(max-width: 767px)").matches
      : true
  );
  const [activeFacet, setActiveFacet] = useState<FacetField>("categories");
  const [facetSearch, setFacetSearch] = useState("");
  const [facetValues, setFacetValues] = useState<FacetValue[]>([]);
  const [facetTotal, setFacetTotal] = useState(0);
  const [facetLoading, setFacetLoading] = useState(false);

  const [results, setResults] = useState<SearchResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [bookmarkingId, setBookmarkingId] = useState<string | null>(null);

  async function bookmarkItem(item: SearchItem) {
    setBookmarkingId(`${item.content_type}:${item.id}`);
    setError(null);
    try {
      const res = await fetch("/api/library/bookmark", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          content_type: item.content_type,
          item_id: item.id,
        }),
      });
      const body = (await res.json().catch(() => ({}))) as { error?: string };
      if (!res.ok) throw new Error(body.error || `HTTP ${res.status}`);
      setResults((prev) =>
        prev
          ? {
              ...prev,
              items: prev.items.map((it) =>
                it.id === item.id && it.content_type === item.content_type
                  ? { ...it, in_library: true }
                  : it
              ),
            }
          : prev
      );
      onLibraryChanged?.();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBookmarkingId(null);
    }
  }

  // Debounce search query
  useEffect(() => {
    const timer = window.setTimeout(() => {
      setQuery(queryInput.trim());
      setOffset(0);
    }, 300);
    return () => window.clearTimeout(timer);
  }, [queryInput]);

  // Load facet options when facet tab, type, library mode, or facet search changes
  useEffect(() => {
    if (!facetsOpen) return;
    let cancelled = false;
    setFacetLoading(true);

    const params = new URLSearchParams();
    params.set("type", mediaType);
    params.set("in_library", inLibrary ? "true" : "false");
    params.set("sort", activeFacet === "years" ? "name" : "count");
    params.set("limit", "40");
    if (facetSearch.trim()) params.set("q", facetSearch.trim());

    fetch(`/api/facets/${activeFacet}?${params.toString()}`)
      .then(async (res) => {
        if (!res.ok) {
          throw new Error(`HTTP ${res.status}`);
        }
        return (await res.json()) as FacetListResponse;
      })
      .then((payload) => {
        if (cancelled) return;
        setFacetValues(payload.items ?? []);
        setFacetTotal(payload.total ?? 0);
      })
      .catch(() => {
        if (cancelled) return;
        setFacetValues([]);
        setFacetTotal(0);
      })
      .finally(() => {
        if (!cancelled) setFacetLoading(false);
      });

    return () => {
      cancelled = true;
    };
  }, [activeFacet, mediaType, inLibrary, facetSearch, facetsOpen, refreshKey]);

  const activeFilterEntries = Object.entries(filters).filter(([, v]) => v);
  const hasNarrowFilters = activeFilterEntries.length > 0;
  const canSearch =
    inLibrary || hasNarrowFilters || query.length >= 2;

  // Run catalog search
  useEffect(() => {
    if (!canSearch) {
      setResults(null);
      setError(null);
      setLoading(false);
      return;
    }

    let cancelled = false;
    setLoading(true);
    setError(null);

    const params = new URLSearchParams();
    params.set("type", mediaType);
    params.set("in_library", inLibrary ? "true" : "false");
    params.set("limit", String(PAGE_SIZE));
    params.set("offset", String(offset));
    if (query) params.set("q", query);
    for (const [k, v] of activeFilterEntries) {
      params.set(k, v);
    }

    fetch(`/api/search?${params.toString()}`)
      .then(async (res) => {
        const body = (await res.json().catch(() => ({}))) as SearchResponse & {
          error?: string;
        };
        if (!res.ok) {
          throw new Error(body.error || `Search failed (HTTP ${res.status})`);
        }
        return body;
      })
      .then((payload) => {
        if (cancelled) return;
        setResults(payload);
      })
      .catch((err) => {
        if (cancelled) return;
        setError(err instanceof Error ? err.message : String(err));
        setResults(null);
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });

    return () => {
      cancelled = true;
    };
  }, [mediaType, inLibrary, query, filters, offset, canSearch, refreshKey]);

  useEffect(() => {
    if (refreshKey > 0) setOffset(0);
  }, [refreshKey]);

  function setFacetFilter(param: string, value: string) {
    setFilters((prev) => {
      if (prev[param] === value) {
        const next = { ...prev };
        delete next[param];
        return next;
      }
      return { ...prev, [param]: value };
    });
    setOffset(0);
  }

  function removeFilter(param: string) {
    setFilters((prev) => {
      const next = { ...prev };
      delete next[param];
      return next;
    });
    setOffset(0);
  }

  function clearAll() {
    setQueryInput("");
    setQuery("");
    setFilters({});
    setOffset(0);
  }

  const total = results?.total ?? 0;
  const pageStart = total === 0 ? 0 : offset + 1;
  const pageEnd = Math.min(offset + PAGE_SIZE, total);

  function legacyHref(item: SearchItem): string {
    if (item.in_library && item.slug) {
      return `/library/${encodeURIComponent(item.slug)}`;
    }
    return `/item/${encodeURIComponent(item.content_type)}/${encodeURIComponent(item.id)}`;
  }

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="flex items-center gap-2 text-2xl font-semibold tracking-tight">
            <Search className="size-5 text-muted-foreground" />
            Search and Filter
          </h1>
        </div>

        <Button
          variant={facetsOpen ? "secondary" : "outline"}
          size="sm"
          onClick={() => setFacetsOpen((o) => !o)}
        >
          <SlidersHorizontal />
          {facetsOpen ? "Hide Filters" : "Show Filters"}
        </Button>
      </div>

      {/* Controls Row */}
      <div className="flex flex-nowrap items-center gap-2 md:gap-3">
        <div className="relative min-w-0 flex-1">
          <Search className="pointer-events-none absolute top-2.5 left-2.5 size-4 text-muted-foreground" />
          <Input
            type="search"
            value={queryInput}
            onChange={(e) => setQueryInput(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter") {
                setQuery(queryInput.trim());
                setOffset(0);
              }
            }}
            placeholder="Search titles, plot, cast, director... (min 2 chars)"
            className="pl-8"
          />
        </div>

        <select
          aria-label="Filter media type"
          value={mediaType}
          onChange={(e) => {
            setMediaType(e.target.value as MediaTypeFilter);
            setOffset(0);
          }}
          className="h-9 shrink-0 rounded-md border border-input bg-background px-2 text-sm shadow-xs outline-none focus-visible:border-ring focus-visible:ring-[3px] focus-visible:ring-ring/50"
        >
          <option value="all">All</option>
          <option value="series">Series</option>
          <option value="movie">Movies</option>
        </select>

        <Button
          variant={inLibrary ? "default" : "outline"}
          size="sm"
          className="hidden h-9 shrink-0 md:inline-flex"
          onClick={() => {
            setInLibrary((v) => !v);
            setOffset(0);
          }}
        >
          <Library />
          In Library Only
        </Button>
      </div>

      {/* Active Filter Chips */}
      {(activeFilterEntries.length > 0 || query) && (
        <div className="flex flex-wrap items-center gap-2">
          {query && (
            <Badge variant="secondary" className="gap-1.5 py-1 pl-2.5 pr-1.5">
              <span>q: {query}</span>
              <button
                type="button"
                onClick={() => {
                  setQueryInput("");
                  setQuery("");
                  setOffset(0);
                }}
                className="cursor-pointer rounded-full p-0.5 hover:bg-muted-foreground/20"
                aria-label="Clear search text"
              >
                <X className="size-3" />
              </button>
            </Badge>
          )}
          {activeFilterEntries.map(([param, val]) => (
            <Badge
              key={param}
              variant="info"
              className="gap-1.5 py-1 pl-2.5 pr-1.5"
            >
              <span>
                {param}: {val}
              </span>
              <button
                type="button"
                onClick={() => removeFilter(param)}
                className="cursor-pointer rounded-full p-0.5 hover:bg-current/15"
                aria-label={`Remove ${param} filter`}
              >
                <X className="size-3" />
              </button>
            </Badge>
          ))}
          <Button variant="ghost" size="sm" className="h-7" onClick={clearAll}>
            Clear all
          </Button>
        </div>
      )}

      {/* Facets Panel */}
      {facetsOpen && (
        <Card>
          <CardHeader className="pb-2">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <Tabs
                value={activeFacet}
                onValueChange={(v) => {
                  setActiveFacet(v as FacetField);
                  setFacetSearch("");
                }}
              >
                <TabsList className="h-auto flex-wrap">
                  {FACET_META.map((fm) => (
                    <TabsTrigger key={fm.field} value={fm.field}>
                      {fm.label}
                      {filters[fm.param] ? " •" : ""}
                    </TabsTrigger>
                  ))}
                </TabsList>
              </Tabs>

              <Input
                type="search"
                value={facetSearch}
                onChange={(e) => setFacetSearch(e.target.value)}
                placeholder={`Filter ${activeFacet}...`}
                className="h-8 w-full text-xs sm:w-52"
              />
            </div>
          </CardHeader>
          <CardContent>
            {facetLoading ? (
              <div className="flex flex-wrap gap-2">
                {Array.from({ length: 8 }).map((_, i) => (
                  <Skeleton key={i} className="h-7 w-24 rounded-full" />
                ))}
              </div>
            ) : facetValues.length === 0 ? (
              <p className="text-xs text-muted-foreground">
                No facet values found.
              </p>
            ) : (
              <div className="flex max-h-44 flex-wrap gap-1.5 overflow-y-auto pr-1">
                {facetValues.map((fv) => {
                  const param =
                    FACET_META.find((m) => m.field === activeFacet)?.param ??
                    activeFacet;
                  const selected = filters[param] === fv.value;
                  return (
                    <Button
                      key={fv.value}
                      size="sm"
                      variant={selected ? "default" : "outline"}
                      className="h-7 rounded-full px-2.5 text-xs"
                      onClick={() => setFacetFilter(param, fv.value)}
                    >
                      <span className="max-w-[180px] truncate">{fv.value}</span>
                      <span className="ml-1 opacity-65">{fv.count}</span>
                    </Button>
                  );
                })}
                {facetTotal > facetValues.length && (
                  <span className="self-center px-2 text-xs text-muted-foreground">
                    +{facetTotal - facetValues.length} more (filter above)
                  </span>
                )}
              </div>
            )}
          </CardContent>
        </Card>
      )}

      <Separator />

      {error && (
        <Alert variant="destructive">
          <div>
            <AlertTitle>Search error</AlertTitle>
            <AlertDescription>{error}</AlertDescription>
          </div>
        </Alert>
      )}

      {/* Results Area */}
      {!canSearch ? (
        <Card>
          <CardContent className="py-12 text-center">
            <Search className="mx-auto mb-2 size-8 text-muted-foreground/50" />
            <p className="text-sm font-medium">Start searching or filtering</p>
            <p className="mt-1 text-xs text-muted-foreground">
              Enter at least 2 characters, pick a facet filter above, or toggle{" "}
              <strong>In Library Only</strong>.
            </p>
          </CardContent>
        </Card>
      ) : loading ? (
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3">
          {Array.from({ length: 6 }).map((_, i) => (
            <Card key={i}>
              <CardHeader>
                <Skeleton className="h-5 w-3/4" />
                <Skeleton className="h-3 w-1/2" />
              </CardHeader>
              <CardContent className="space-y-2">
                <Skeleton className="h-3 w-full" />
                <Skeleton className="h-3 w-4/5" />
              </CardContent>
            </Card>
          ))}
        </div>
      ) : results && results.items.length === 0 ? (
        <Card>
          <CardContent className="py-10 text-center">
            <p className="text-sm font-medium">No matching titles found</p>
            <p className="mt-1 text-xs text-muted-foreground">
              Try broadening your search query or clearing a filter.
            </p>
          </CardContent>
        </Card>
      ) : (
        results && (
          <div className="space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-muted-foreground">
              <span>
                Showing <strong className="text-foreground">{pageStart}</strong>
                –<strong className="text-foreground">{pageEnd}</strong> of{" "}
                <strong className="text-foreground">{total}</strong> results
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
              {results.items.map((item) => {
                const isSeries = item.content_type === "series";
                return (
                  <Card
                    key={`${item.content_type}:${item.id}:${item.slug}`}
                    role={onOpenItem ? "button" : undefined}
                    tabIndex={onOpenItem ? 0 : undefined}
                    onClick={() => {
                      if (onOpenItem) {
                        onOpenItem({
                          contentType: isSeries ? "series" : "movie",
                          key: item.in_library && item.slug ? item.slug : item.id,
                        });
                      }
                    }}
                    onKeyDown={(e) => {
                      if (onOpenItem && (e.key === "Enter" || e.key === " ")) {
                        e.preventDefault();
                        onOpenItem({
                          contentType: isSeries ? "series" : "movie",
                          key: item.in_library && item.slug ? item.slug : item.id,
                        });
                      }
                    }}
                    className={
                      onOpenItem
                        ? "cursor-pointer justify-between transition-colors hover:border-ring/60 hover:bg-accent/30"
                        : "justify-between transition-colors hover:border-ring/50"
                    }
                  >
                    <CardHeader className="pb-2">
                      <div className="flex items-start gap-3">
                        <PosterThumb item={item} />
                        <div className="min-w-0 flex-1 space-y-1">
                          <div className="flex items-start justify-between gap-2">
                            <CardTitle className="line-clamp-2 text-base leading-snug">
                              {item.name}
                            </CardTitle>
                            <Badge
                              variant={isSeries ? "info" : "secondary"}
                              className="gap-1"
                            >
                              {isSeries ? (
                                <Tv className="size-3" />
                              ) : (
                                <Film className="size-3" />
                              )}
                              {isSeries ? "Series" : "Movie"}
                            </Badge>
                          </div>
                          <CardDescription className="flex flex-wrap items-center gap-x-2 gap-y-0.5 text-xs">
                            {item.category && <span>{item.category}</span>}
                            {item.release_date && <span>{item.release_date}</span>}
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

                    <CardContent className="space-y-2 pb-3">
                      {item.plot && (
                        <p className="line-clamp-3 text-xs text-muted-foreground">
                          {stripHtml(item.plot)}
                        </p>
                      )}
                      {item.genre && (
                        <div className="text-xs text-muted-foreground">
                          <span className="font-medium text-foreground">
                            Genre:
                          </span>{" "}
                          {item.genre}
                        </div>
                      )}
                    </CardContent>

                    <CardFooter className="justify-between gap-2 border-t pt-3">
                      {item.in_library ? (
                        <Badge variant="success" className="gap-1">
                          <Library className="size-3" />
                          In Library
                        </Badge>
                      ) : (
                        <Button
                          size="sm"
                          variant="secondary"
                          className="h-7 text-xs"
                          disabled={bookmarkingId === `${item.content_type}:${item.id}`}
                          onClick={(e) => {
                            e.stopPropagation();
                            bookmarkItem(item);
                          }}
                        >
                          <BookmarkPlus className="size-3" />
                          {bookmarkingId === `${item.content_type}:${item.id}`
                            ? "Adding..."
                            : "Bookmark"}
                        </Button>
                      )}
                      {onOpenItem ? (
                        <Button
                          size="sm"
                          variant="outline"
                          className="h-7"
                          onClick={() =>
                            onOpenItem({
                              contentType: isSeries ? "series" : "movie",
                              key: item.in_library && item.slug ? item.slug : item.id,
                            })
                          }
                        >
                          {item.in_library ? "Open" : "Details"}
                        </Button>
                      ) : (
                        <Button asChild size="sm" variant="outline" className="h-7">
                          <a href={legacyHref(item)}>
                            {item.in_library ? "Open" : "Details"}
                            <ExternalLink className="size-3" />
                          </a>
                        </Button>
                      )}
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
