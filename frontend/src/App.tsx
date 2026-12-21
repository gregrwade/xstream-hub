import { useEffect, useState } from "react";
import {
  Download,
  ExternalLink,
  Library,
  Moon,
  Radio,
  Search,
  Sun,
} from "lucide-react";
import { DownloadManager } from "@/components/DownloadManager";
import { SearchBrowser } from "@/components/SearchBrowser";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";

type ActiveView = "downloads" | "search";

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

function getViewFromHash(): ActiveView {
  const hash = (window.location.hash || "").toLowerCase();
  if (hash === "#/search" || hash === "#search") return "search";
  return "downloads";
}

export function App() {
  const [dark, setDark] = useState<boolean>(getInitialDark);
  const [view, setView] = useState<ActiveView>(getViewFromHash);

  useEffect(() => {
    document.documentElement.classList.toggle("dark", dark);
    try {
      localStorage.setItem("xstream-theme", dark ? "dark" : "light");
    } catch {
      // Ignore storage access errors
    }
  }, [dark]);

  useEffect(() => {
    const onHashChange = () => setView(getViewFromHash());
    window.addEventListener("hashchange", onHashChange);
    return () => window.removeEventListener("hashchange", onHashChange);
  }, []);

  function navigate(next: ActiveView) {
    setView(next);
    window.location.hash = `#/${next}`;
  }

  return (
    <div className="min-h-screen bg-background text-foreground">
      <header className="sticky top-0 z-40 border-b bg-card/80 backdrop-blur-sm">
        <div className="mx-auto flex max-w-5xl flex-wrap items-center justify-between gap-3 px-4 py-3">
          <div className="flex flex-wrap items-center gap-4">
            <div className="flex items-center gap-2">
              <span className="text-base font-semibold tracking-tight">
                xstream-util
              </span>
              <Badge variant="outline" className="text-[10px]">
                SPA
              </Badge>
            </div>
            <nav className="flex flex-wrap items-center gap-1 text-sm">
              <Button
                variant={view === "downloads" ? "secondary" : "ghost"}
                size="sm"
                className="h-8"
                onClick={() => navigate("downloads")}
              >
                <Download />
                Downloads
              </Button>
              <Button
                variant={view === "search" ? "secondary" : "ghost"}
                size="sm"
                className="h-8"
                onClick={() => navigate("search")}
              >
                <Search />
                Search
              </Button>
              <Button
                variant="ghost"
                size="sm"
                className="h-8 text-muted-foreground"
                disabled
                title="Planned in #16"
              >
                <Library />
                Library
              </Button>
              <Button
                variant="ghost"
                size="sm"
                className="h-8 text-muted-foreground"
                disabled
                title="Planned in #17"
              >
                <Radio />
                Live
              </Button>
            </nav>
          </div>

          <div className="flex items-center gap-2">
            <Button
              variant="ghost"
              size="icon"
              className="size-8"
              onClick={() => setDark((d) => !d)}
              aria-label="Toggle color theme"
              title={dark ? "Switch to light mode" : "Switch to dark mode"}
            >
              {dark ? <Sun className="size-4" /> : <Moon className="size-4" />}
            </Button>
            <Button asChild variant="outline" size="sm" className="h-8">
              <a href="/">
                Legacy UI
                <ExternalLink />
              </a>
            </Button>
          </div>
        </div>
      </header>

      <main className="mx-auto max-w-5xl px-4 py-6">
        {view === "search" ? <SearchBrowser /> : <DownloadManager />}
      </main>
    </div>
  );
}
export default App;
