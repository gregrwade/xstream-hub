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
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";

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

export function App() {
  const [dark, setDark] = useState<boolean>(getInitialDark);

  useEffect(() => {
    document.documentElement.classList.toggle("dark", dark);
    try {
      localStorage.setItem("xstream-theme", dark ? "dark" : "light");
    } catch {
      // Ignore storage access errors
    }
  }, [dark]);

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
              <Button variant="secondary" size="sm" className="h-8">
                <Download />
                Downloads
              </Button>
              <Button
                variant="ghost"
                size="sm"
                className="h-8 text-muted-foreground"
                disabled
                title="Planned in #15"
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
        <DownloadManager />
      </main>
    </div>
  );
}
export default App;
