import { useCallback, useEffect, useRef, useState } from "react";
import {
  Download,
  Library,
  Moon,
  Radio,
  Search,
  Sun,
  Trash2,
} from "lucide-react";
import { DownloadManager } from "@/components/DownloadManager";
import {
  LibraryBrowser,
  type LibraryRouteTarget,
} from "@/components/LibraryBrowser";
import { LiveBrowser } from "@/components/LiveBrowser";
import { MediaPreview } from "@/components/MediaPreview";
import { SearchBrowser } from "@/components/SearchBrowser";
import {
  AlertDialog,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";

type ActiveView = "downloads" | "search" | "library" | "live" | "preview";

interface ParsedRoute {
  view: ActiveView;
  libraryTarget: LibraryRouteTarget | null;
  liveChannelId: string | null;
  previewPath: string | null;
  previewToken: string | null;
  previewTitle: string | null;
  previewNext: string;
}

function getInitialDark(): boolean {
  try {
    const saved = localStorage.getItem("xstream-theme");
    if (saved === "dark") return true;
    if (saved === "light") return false;
  } catch {
    // Ignore storage access errors
  }
  return (
    typeof window !== "undefined" &&
    window.matchMedia("(prefers-color-scheme: dark)").matches
  );
}

function parseHashRoute(): ParsedRoute {
  const raw = (window.location.hash || "").replace(/^#/, "");
  const [pathPart, qsPart] = raw.split("?");
  const path = (pathPart || "").toLowerCase();
  const params = new URLSearchParams(qsPart || "");

  if (path === "/preview" || path === "preview") {
    const previewPath = params.get("path");
    const previewToken = params.get("token");
    const previewTitle = params.get("title");
    const previewNext = params.get("next") || "#/library";
    if (previewPath || previewToken) {
      return {
        view: "preview",
        libraryTarget: null,
        liveChannelId: null,
        previewPath,
        previewToken,
        previewTitle,
        previewNext,
      };
    }
  }

  if (path === "/search" || path === "search") {
    return {
      view: "search",
      libraryTarget: null,
      liveChannelId: null,
      previewPath: null,
      previewToken: null,
      previewTitle: null,
      previewNext: "#/downloads",
    };
  }

  const liveMatch = pathPart.match(/^\/?live\/([^/]+)$/i);
  if (liveMatch) {
    return {
      view: "live",
      libraryTarget: null,
      liveChannelId: decodeURIComponent(liveMatch[1]),
      previewPath: null,
      previewToken: null,
      previewTitle: null,
      previewNext: "#/live",
    };
  }
  if (path === "/live" || path === "live") {
    return {
      view: "live",
      libraryTarget: null,
      liveChannelId: null,
      previewPath: null,
      previewToken: null,
      previewTitle: null,
      previewNext: "#/live",
    };
  }

  const libDetailMatch = pathPart.match(/^\/?library\/(series|movie)\/([^/]+)$/i);
  if (libDetailMatch) {
    const contentType =
      libDetailMatch[1].toLowerCase() === "series" ? "series" : "movie";
    const key = decodeURIComponent(libDetailMatch[2]);
    const seasonRaw = params.get("season");
    const season =
      seasonRaw && !Number.isNaN(Number(seasonRaw)) ? Number(seasonRaw) : null;
    return {
      view: "library",
      libraryTarget: { contentType, key, season },
      liveChannelId: null,
      previewPath: null,
      previewToken: null,
      previewTitle: null,
      previewNext: "#/library",
    };
  }

  if (path === "/library" || path === "library") {
    return {
      view: "library",
      libraryTarget: null,
      liveChannelId: null,
      previewPath: null,
      previewToken: null,
      previewTitle: null,
      previewNext: "#/library",
    };
  }

  if (path === "/downloads" || path === "downloads") {
    return {
      view: "downloads",
      libraryTarget: null,
      liveChannelId: null,
      previewPath: null,
      previewToken: null,
      previewTitle: null,
      previewNext: "#/downloads",
    };
  }

  return {
    view: "library",
    libraryTarget: null,
    liveChannelId: null,
    previewPath: null,
    previewToken: null,
    previewTitle: null,
    previewNext: "#/library",
  };
}

export function App() {
  const [dark, setDark] = useState<boolean>(getInitialDark);
  const [route, setRoute] = useState<ParsedRoute>(parseHashRoute);
  const [visited, setVisited] = useState({
    library: route.view === "library",
    live: route.view === "live",
    search: route.view === "search",
    downloads: route.view === "downloads",
  });
  const [lastLibraryTarget, setLastLibraryTarget] =
    useState<LibraryRouteTarget | null>(route.libraryTarget);
  const [lastLibraryHash, setLastLibraryHash] = useState<string>(
    route.view === "library" && window.location.hash
      ? window.location.hash
      : "#/library"
  );
  const [detailReturnView, setDetailReturnView] = useState<"library" | "search">("library");
  const returnScrollRef = useRef<number>(0);
  const pendingScrollRef = useRef<number | null>(null);
  const [theaterMode, setTheaterMode] = useState(false);
  const [libraryRefreshKey, setLibraryRefreshKey] = useState(0);
  const [adultEnabled, setAdultEnabled] = useState(false);
  const [adultUnlocked, setAdultUnlocked] = useState(false);
  const [adultRefreshKey, setAdultRefreshKey] = useState(0);
  const [pinDialogOpen, setPinDialogOpen] = useState(false);
  const [pinInput, setPinInput] = useState("");
  const [pinError, setPinError] = useState<string | null>(null);
  const [pinBusy, setPinBusy] = useState(false);
  const notifyLibraryChanged = useCallback(
    () => setLibraryRefreshKey((k) => k + 1),
    []
  );
  const [clearingCache, setClearingCache] = useState(false);
  const [cacheNotice, setCacheNotice] = useState<string | null>(null);
  const [appVersion, setAppVersion] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    fetch("/api/version")
      .then((res) => (res.ok ? res.json() : null))
      .then((body: { version?: string } | null) => {
        if (!cancelled && body?.version) setAppVersion(body.version);
      })
      .catch(() => {
        // Ignore version lookup failures
      });
    fetch("/api/adult/status")
      .then((res) => (res.ok ? res.json() : null))
      .then((body: { enabled?: boolean; unlocked?: boolean } | null) => {
        if (!cancelled && body) {
          setAdultEnabled(Boolean(body.enabled));
          setAdultUnlocked(Boolean(body.unlocked));
        }
      })
      .catch(() => {
        // Ignore adult status lookup failures
      });
    return () => {
      cancelled = true;
    };
  }, []);

  async function handlePinUnlock(e: React.FormEvent) {
    e.preventDefault();
    setPinBusy(true);
    setPinError(null);
    try {
      const res = await fetch("/api/adult/unlock", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ pin: pinInput }),
      });
      const body = (await res.json().catch(() => ({}))) as {
        error?: string;
        unlocked?: boolean;
      };
      if (!res.ok) {
        setPinError(body.error || "Invalid PIN");
        setPinInput("");
        return;
      }
      setAdultUnlocked(true);
      setAdultRefreshKey((k) => k + 1);
      setPinDialogOpen(false);
      setPinInput("");
    } catch (err) {
      setPinError(err instanceof Error ? err.message : String(err));
    } finally {
      setPinBusy(false);
    }
  }

  async function handleAdultLock() {
    setPinBusy(true);
    setPinError(null);
    try {
      await fetch("/api/adult/lock", { method: "POST" });
      setAdultUnlocked(false);
      setAdultRefreshKey((k) => k + 1);
      if (route.view === "live" && route.liveChannelId) {
        window.location.hash = "#/live";
      }
      setPinDialogOpen(false);
    } catch (err) {
      setPinError(err instanceof Error ? err.message : String(err));
    } finally {
      setPinBusy(false);
    }
  }

  async function handleClearCache() {
    setClearingCache(true);
    setCacheNotice(null);
    try {
      const res = await fetch("/api/cache/clear", { method: "POST" });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      setCacheNotice("Cleared");
      window.setTimeout(() => setCacheNotice(null), 2500);
    } catch {
      setCacheNotice("Error");
      window.setTimeout(() => setCacheNotice(null), 3000);
    } finally {
      setClearingCache(false);
    }
  }

  useEffect(() => {
    document.documentElement.classList.toggle("dark", dark);
    try {
      localStorage.setItem("xstream-theme", dark ? "dark" : "light");
    } catch {
      // Ignore storage access errors
    }
  }, [dark]);

  useEffect(() => {
    const onHashChange = () => {
      setRoute(parseHashRoute());
      setTheaterMode(false);
    };
    window.addEventListener("hashchange", onHashChange);
    return () => window.removeEventListener("hashchange", onHashChange);
  }, []);

  useEffect(() => {
    const view = route.view;
    if (
      view === "library" ||
      view === "live" ||
      view === "search" ||
      view === "downloads"
    ) {
      setVisited((prev) => (prev[view] ? prev : { ...prev, [view]: true }));
    }
    if (view === "library") {
      setLastLibraryTarget(route.libraryTarget);
      setLastLibraryHash(window.location.hash || "#/library");
    }
    if (pendingScrollRef.current !== null && (view === "search" || view === "library")) {
      const y = pendingScrollRef.current;
      pendingScrollRef.current = null;
      window.requestAnimationFrame(() => window.scrollTo(0, y));
    }
  }, [route]);

  useEffect(() => {
    if (!theaterMode) return;
    const onKey = (ev: KeyboardEvent) => {
      if (ev.key === "Escape") setTheaterMode(false);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [theaterMode]);

  function navigate(next: ActiveView) {
    if (
      (next === "live" || next === "search") &&
      route.view === next &&
      adultEnabled
    ) {
      setPinError(null);
      setPinInput("");
      setPinDialogOpen(true);
      return;
    }
    if (next === "library" && route.view !== "library" && lastLibraryHash) {
      window.location.hash = lastLibraryHash;
      return;
    }
    window.location.hash = `#/${next}`;
  }

  function openLibraryItem(
    target: LibraryRouteTarget,
    from: "library" | "search" = "library"
  ) {
    returnScrollRef.current = window.scrollY;
    setDetailReturnView(from);
    const qs = target.season ? `?season=${target.season}` : "";
    window.location.hash = `#/library/${target.contentType}/${encodeURIComponent(target.key)}${qs}`;
    window.scrollTo(0, 0);
  }

  function openLiveChannel(channelId: string) {
    window.location.hash = `#/live/${encodeURIComponent(channelId)}`;
  }

  function goToHash(targetHash: string) {
    window.location.hash = targetHash.startsWith("#")
      ? targetHash
      : `#${targetHash}`;
  }

  return (
    <div className="min-h-screen bg-background text-foreground">
      <header className="sticky top-0 z-40 border-b bg-card/80 backdrop-blur-sm">
        <div className="mx-auto flex max-w-5xl flex-nowrap items-center justify-between gap-1 px-2 py-2 md:gap-3 md:px-4 md:py-3">
          <div className="flex min-w-0 flex-1 items-center gap-4 md:flex-initial">
            <div className="hidden flex-col leading-none md:flex">
              <span className="text-base font-semibold tracking-tight leading-tight">
                xstream-hub
              </span>
              {appVersion && (
                <span className="text-[10px] leading-tight text-muted-foreground">
                  v{appVersion}
                </span>
              )}
            </div>
            <nav className="flex flex-1 flex-nowrap items-center gap-0.5 text-sm md:flex-initial md:gap-1">
              <Button
                variant={route.view === "library" ? "secondary" : "ghost"}
                size="sm"
                className="h-8 gap-1 px-2 text-xs md:gap-1.5 md:px-3 md:text-sm"
                onClick={() => navigate("library")}
              >
                <Library className="size-3.5 md:size-4" />
                Library
              </Button>
              <Button
                variant={route.view === "live" ? "secondary" : "ghost"}
                size="sm"
                className="h-8 gap-1 px-2 text-xs md:gap-1.5 md:px-3 md:text-sm"
                onClick={() => navigate("live")}
              >
                <Radio className="size-3.5 md:size-4" />
                Live
                {adultEnabled && adultUnlocked && (
                  <span
                    className="size-1.5 rounded-full bg-amber-500"
                    title="Filtered categories unlocked"
                  />
                )}
              </Button>
              <Button
                variant={route.view === "search" ? "secondary" : "ghost"}
                size="sm"
                className="h-8 gap-1 px-2 text-xs md:gap-1.5 md:px-3 md:text-sm"
                onClick={() => navigate("search")}
              >
                <Search className="size-3.5 md:size-4" />
                Search
                {adultEnabled && adultUnlocked && (
                  <span
                    className="size-1.5 rounded-full bg-amber-500"
                    title="Filtered categories unlocked"
                  />
                )}
              </Button>
              <Button
                variant={route.view === "downloads" ? "secondary" : "ghost"}
                size="sm"
                className="h-8 gap-1 px-2 text-xs md:gap-1.5 md:px-3 md:text-sm"
                onClick={() => navigate("downloads")}
              >
                <Download className="size-3.5 md:size-4" />
                Downloads
              </Button>
            </nav>
          </div>

          <div className="flex shrink-0 items-center gap-1 md:gap-2">
            <Button
              variant="outline"
              size="sm"
              className="hidden h-8 text-xs md:inline-flex"
              disabled={clearingCache}
              onClick={handleClearCache}
              title="Clear TVMaze, season/VOD, and IPTV metadata caches (keeps library and media files)"
            >
              <Trash2 className="size-3.5" />
              {cacheNotice ?? (clearingCache ? "Clearing..." : "Clear Cache")}
            </Button>
            <Button
              asChild
              variant="ghost"
              size="sm"
              className="hidden h-8 text-xs md:inline-flex"
            >
              <a href="/api-test">API Test</a>
            </Button>
            <Button
              variant="ghost"
              size="icon"
              className="size-8 shrink-0"
              onClick={() => setDark((d) => !d)}
              aria-label="Toggle color theme"
              title={dark ? "Switch to light mode" : "Switch to dark mode"}
            >
              {dark ? <Sun className="size-4" /> : <Moon className="size-4" />}
            </Button>
          </div>
        </div>
      </header>

      <main
        className={
          theaterMode
            ? "mx-auto w-full max-w-none px-0 py-2"
            : "mx-auto max-w-5xl px-3 py-4 md:px-4 md:py-6"
        }
      >
        {route.view === "preview" && (route.previewPath || route.previewToken) && (
          <MediaPreview
            relPath={route.previewPath}
            streamToken={route.previewToken}
            title={route.previewTitle}
            nextHash={route.previewNext}
            onBack={goToHash}
            theaterMode={theaterMode}
            onToggleTheater={() => setTheaterMode((t) => !t)}
          />
        )}
        {visited.search && (
          <div className={route.view === "search" ? undefined : "hidden"}>
            <SearchBrowser
              onOpenItem={(target) => openLibraryItem(target, "search")}
              onLibraryChanged={notifyLibraryChanged}
              refreshKey={adultRefreshKey}
            />
          </div>
        )}
        {visited.library && (
          <div className={route.view === "library" ? undefined : "hidden"}>
            <LibraryBrowser
              selected={
                route.view === "library"
                  ? route.libraryTarget
                  : lastLibraryTarget
              }
              refreshKey={libraryRefreshKey}
              backLabel={detailReturnView === "search" ? "Search" : "Library"}
              onSelect={(target) => openLibraryItem(target, "library")}
              onClearSelected={() => {
                const targetView = detailReturnView;
                const savedScroll = returnScrollRef.current;
                setDetailReturnView("library");
                setLastLibraryHash("#/library");
                setLastLibraryTarget(null);
                pendingScrollRef.current = savedScroll;
                window.location.hash =
                  targetView === "search" ? "#/search" : "#/library";
              }}
            />
          </div>
        )}
        {visited.live && (
          <div className={route.view === "live" ? undefined : "hidden"}>
            <LiveBrowser
              activeChannelId={
                route.view === "live" ? route.liveChannelId : null
              }
              onSelectChannel={openLiveChannel}
              onClearChannel={() => {
                window.location.hash = "#/live";
              }}
              theaterMode={theaterMode}
              onToggleTheater={() => setTheaterMode((t) => !t)}
              refreshKey={adultRefreshKey}
            />
          </div>
        )}
        {visited.downloads && (
          <div className={route.view === "downloads" ? undefined : "hidden"}>
            <DownloadManager onLibraryChanged={notifyLibraryChanged} />
          </div>
        )}
      </main>

      <AlertDialog open={pinDialogOpen} onOpenChange={setPinDialogOpen}>
        <AlertDialogContent>
          {adultUnlocked ? (
            <>
              <AlertDialogHeader>
                <AlertDialogTitle>Filtered categories unlocked</AlertDialogTitle>
                <AlertDialogDescription>
                  Excluded categories are currently visible in Live and Search.
                  Lock again to hide them immediately.
                </AlertDialogDescription>
              </AlertDialogHeader>
              {pinError && (
                <p className="text-sm text-destructive">{pinError}</p>
              )}
              <AlertDialogFooter>
                <Button
                  type="button"
                  variant="outline"
                  disabled={pinBusy}
                  onClick={() => setPinDialogOpen(false)}
                >
                  Keep Unlocked
                </Button>
                <Button
                  type="button"
                  variant="destructive"
                  disabled={pinBusy}
                  onClick={handleAdultLock}
                >
                  {pinBusy ? "Locking..." : "Lock Now"}
                </Button>
              </AlertDialogFooter>
            </>
          ) : (
            <form onSubmit={handlePinUnlock} className="space-y-4">
              <AlertDialogHeader>
                <AlertDialogTitle>Enter PIN</AlertDialogTitle>
                <AlertDialogDescription>
                  Enter the unlock PIN to temporarily show excluded categories
                  in Live and Search.
                </AlertDialogDescription>
              </AlertDialogHeader>
              <div className="space-y-2">
                <Input
                  type="password"
                  inputMode="numeric"
                  autoComplete="off"
                  autoFocus
                  placeholder="PIN"
                  value={pinInput}
                  onChange={(e) => setPinInput(e.target.value)}
                />
                {pinError && (
                  <p className="text-sm text-destructive">{pinError}</p>
                )}
              </div>
              <AlertDialogFooter>
                <Button
                  type="button"
                  variant="outline"
                  disabled={pinBusy}
                  onClick={() => setPinDialogOpen(false)}
                >
                  Cancel
                </Button>
                <Button type="submit" disabled={pinBusy || !pinInput}>
                  {pinBusy ? "Unlocking..." : "Unlock"}
                </Button>
              </AlertDialogFooter>
            </form>
          )}
        </AlertDialogContent>
      </AlertDialog>
    </div>
  );
}
export default App;
