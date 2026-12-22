import { useEffect, useMemo, useRef, useState } from "react";
import {
  BookmarkPlus,
  Download,
  Library,
  Play,
  RotateCcw,
  Search,
  Trash2,
  X,
  XCircle,
} from "lucide-react";
import { useEventStream } from "@/hooks/useEventStream";
import type { DownloadJob, DownloadsEventPayload } from "@/lib/types";
import { cn } from "@/lib/utils";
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
import { Progress } from "@/components/ui/progress";
import { Separator } from "@/components/ui/separator";
import { Skeleton } from "@/components/ui/skeleton";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/tabs";

type FilterTab = "all" | "active" | "completed" | "stopped";

function badgeVariantFor(
  status: string
): "default" | "secondary" | "info" | "warning" | "success" | "destructive" {
  switch (status) {
    case "downloading":
      return "info";
    case "paused":
    case "queued":
      return "warning";
    case "completed":
      return "success";
    case "failed":
    case "cancelled":
      return "destructive";
    default:
      return "secondary";
  }
}

export function DownloadManager({
  onLibraryChanged,
}: {
  onLibraryChanged?: () => void;
} = {}) {
  const { data, status: connStatus } =
    useEventStream<DownloadsEventPayload>("downloads");
  const [activeTab, setActiveTab] = useState<FilterTab>("all");
  const [query, setQuery] = useState("");
  const [busyToken, setBusyToken] = useState<string | null>(null);
  const [bulkBusy, setBulkBusy] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);

  const jobs = data?.downloads ?? [];
  const prevStatusesRef = useRef<Map<string, string>>(new Map());

  useEffect(() => {
    const prev = prevStatusesRef.current;
    let newlyCompleted = false;
    const next = new Map<string, string>();
    for (const job of jobs) {
      next.set(job.token, job.status);
      const oldStatus = prev.get(job.token);
      if (oldStatus && oldStatus !== "completed" && job.status === "completed") {
        newlyCompleted = true;
      }
    }
    prevStatusesRef.current = next;
    if (newlyCompleted) {
      onLibraryChanged?.();
    }
  }, [jobs, onLibraryChanged]);

  const stats = useMemo(() => {
    let active = 0;
    let paused = 0;
    let queued = 0;
    let completed = 0;
    let stopped = 0;
    let totalSpeed = 0;
    for (const j of jobs) {
      if (j.status === "downloading") {
        active += 1;
        totalSpeed += Number(j.speed_bps || 0);
      } else if (j.status === "paused") {
        paused += 1;
      } else if (j.status === "queued") {
        queued += 1;
      } else if (j.status === "completed") {
        completed += 1;
      } else if (j.status === "cancelled" || j.status === "failed") {
        stopped += 1;
      }
    }
    return { active, paused, queued, completed, stopped, totalSpeed };
  }, [jobs]);

  const visibleJobs = useMemo(() => {
    const q = query.trim().toLowerCase();
    return jobs.filter((job) => {
      const st = job.status || "";
      if (
        activeTab === "active" &&
        st !== "downloading" &&
        st !== "paused" &&
        st !== "queued"
      ) {
        return false;
      }
      if (activeTab === "completed" && st !== "completed") return false;
      if (activeTab === "stopped" && st !== "cancelled" && st !== "failed") {
        return false;
      }
      if (q) {
        const hay = `${job.slug_filename ?? ""} ${job.token} ${st}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
  }, [jobs, activeTab, query]);

  async function runAction(job: DownloadJob, action: string) {
    setActionError(null);
    setBusyToken(job.token);
    try {
      const res = await fetch(
        `/api/v1/downloads/${encodeURIComponent(job.token)}/${action}`,
        { method: "POST" }
      );
      if (!res.ok) {
        const err = (await res.json().catch(() => ({}))) as { error?: string };
        setActionError(err.error || `Action failed (HTTP ${res.status})`);
      } else if (action === "delete") {
        onLibraryChanged?.();
      }
    } catch (e) {
      setActionError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusyToken(null);
    }
  }

  async function dismissAllCompleted() {
    const completed = jobs.filter((j) => j.status === "completed");
    if (!completed.length) return;
    setActionError(null);
    setBulkBusy("dismiss");
    try {
      for (const job of completed) {
        const res = await fetch(
          `/api/v1/downloads/${encodeURIComponent(job.token)}/dismiss`,
          { method: "POST" }
        );
        if (!res.ok) {
          const err = (await res.json().catch(() => ({}))) as { error?: string };
          setActionError(err.error || `Dismiss failed (HTTP ${res.status})`);
          break;
        }
      }
    } catch (e) {
      setActionError(e instanceof Error ? e.message : String(e));
    } finally {
      setBulkBusy(null);
    }
  }

  async function cancelInactiveQueued() {
    const queued = jobs.filter((j) => j.status === "queued");
    if (!queued.length) return;
    setActionError(null);
    setBulkBusy("cancel");
    try {
      for (const job of queued) {
        const res = await fetch(
          `/api/v1/downloads/${encodeURIComponent(job.token)}/cancel`,
          { method: "POST" }
        );
        if (!res.ok) {
          const err = (await res.json().catch(() => ({}))) as { error?: string };
          setActionError(err.error || `Cancel failed (HTTP ${res.status})`);
          break;
        }
      }
    } catch (e) {
      setActionError(e instanceof Error ? e.message : String(e));
    } finally {
      setBulkBusy(null);
    }
  }

  async function addCompletedToLibrary(job: DownloadJob) {
    setActionError(null);
    setBusyToken(job.token);
    try {
      const res = await fetch("/api/orphans/bookmark", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ rel_path: job.rel_path || job.item_slug || "" }),
      });
      if (!res.ok) {
        const err = (await res.json().catch(() => ({}))) as { error?: string };
        setActionError(err.error || `Failed to bookmark (HTTP ${res.status})`);
      } else {
        onLibraryChanged?.();
      }
    } catch (e) {
      setActionError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusyToken(null);
    }
  }

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="flex items-center gap-2 text-2xl font-semibold tracking-tight">
            <Download className="size-5 text-muted-foreground" />
            Download Manager
          </h1>
        </div>

        <Badge
          variant={
            connStatus === "live"
              ? "success"
              : connStatus === "reconnecting"
                ? "warning"
                : "secondary"
          }
          className="gap-1.5 rounded-full px-3 py-1"
        >
          <span
            className={cn(
              "size-2 rounded-full bg-current",
              connStatus === "live" && "animate-pulse"
            )}
          />
          {connStatus === "live"
            ? "Live (SSE)"
            : connStatus === "reconnecting"
              ? "Reconnecting..."
              : "Connecting..."}
        </Badge>
      </div>

      {actionError && (
        <Alert variant="destructive">
          <div>
            <AlertTitle>Action failed</AlertTitle>
            <AlertDescription>{actionError}</AlertDescription>
          </div>
          <Button
            variant="ghost"
            size="icon"
            className="size-7 text-destructive hover:bg-destructive/15 hover:text-destructive"
            onClick={() => setActionError(null)}
            aria-label="Dismiss error"
          >
            <X className="size-4" />
          </Button>
        </Alert>
      )}

      <Separator />

      <div className="flex flex-wrap items-center justify-between gap-3">
        <Tabs
          value={activeTab}
          onValueChange={(v) => setActiveTab(v as FilterTab)}
        >
          <TabsList className="flex-wrap h-auto">
            <TabsTrigger value="all">All ({jobs.length})</TabsTrigger>
            <TabsTrigger value="active">
              Active ({stats.active + stats.paused + stats.queued})
            </TabsTrigger>
            <TabsTrigger value="completed">
              Completed ({stats.completed})
            </TabsTrigger>
            <TabsTrigger value="stopped">Stopped ({stats.stopped})</TabsTrigger>
          </TabsList>
        </Tabs>

        <div className="flex w-full flex-wrap items-center gap-2 sm:w-auto">
          {(stats.completed > 0 || stats.queued > 0) && (
            <div className="flex items-center gap-1.5">
              {stats.queued > 0 && (
                <Button
                  size="sm"
                  variant="outline"
                  className="h-8 text-xs"
                  disabled={bulkBusy !== null}
                  onClick={cancelInactiveQueued}
                  title="Cancel all queued downloads that have not started yet"
                >
                  <XCircle className="size-3.5" />
                  {bulkBusy === "cancel"
                    ? "Cancelling..."
                    : `Cancel Inactive (${stats.queued})`}
                </Button>
              )}
              {stats.completed > 0 && (
                <Button
                  size="sm"
                  variant="secondary"
                  className="h-8 text-xs"
                  disabled={bulkBusy !== null}
                  onClick={dismissAllCompleted}
                  title="Hide all completed downloads (keeps files on disk)"
                >
                  {bulkBusy === "dismiss"
                    ? "Dismissing..."
                    : `Dismiss All (${stats.completed})`}
                </Button>
              )}
            </div>
          )}

          <div className="relative min-w-0 flex-1 sm:w-64 sm:flex-initial">
            <Search className="pointer-events-none absolute top-2.5 left-2.5 size-4 text-muted-foreground" />
            <Input
              type="search"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="Filter filename or token..."
              className="pl-8"
            />
          </div>
        </div>
      </div>

      <div className="grid gap-3">
        {data === null ? (
          <Card>
            <CardHeader>
              <Skeleton className="h-5 w-1/3" />
              <Skeleton className="h-4 w-1/4" />
            </CardHeader>
            <CardContent className="space-y-2">
              <Skeleton className="h-2 w-full" />
              <Skeleton className="h-4 w-1/2" />
            </CardContent>
          </Card>
        ) : visibleJobs.length === 0 ? (
          <Card>
            <CardContent className="py-10 text-center">
              <Download className="mx-auto mb-2 size-8 text-muted-foreground/50" />
              <p className="text-sm font-medium">No matching downloads</p>
              <p className="mt-1 text-xs text-muted-foreground">
                Start a download from Library or Search, or change your filter.
              </p>
            </CardContent>
          </Card>
        ) : (
          visibleJobs.map((job) => {
            const isStopped =
              job.status === "failed" || job.status === "cancelled";
            const isBusy = busyToken === job.token;
            const indicatorClass =
              job.status === "completed"
                ? "bg-emerald-600"
                : job.status === "paused"
                  ? "bg-amber-500"
                  : isStopped
                    ? "bg-destructive"
                    : "bg-primary";

            return (
              <Card
                key={job.token}
                className="transition-colors hover:border-ring/50"
              >
                <CardHeader className="flex-row items-start justify-between gap-3">
                  <div className="min-w-0">
                    <CardTitle className="break-all text-base">
                      {job.slug_filename || job.token}
                    </CardTitle>
                    <CardDescription className="mt-1 font-mono text-xs">
                      token: {job.token}
                    </CardDescription>
                  </div>
                  <Badge variant={badgeVariantFor(job.status)}>
                    {job.status}
                  </Badge>
                </CardHeader>

                <CardContent className="space-y-2.5">
                  <Progress
                    value={Number(job.percent || 0)}
                    indicatorClassName={indicatorClass}
                  />
                  <div className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-muted-foreground">
                    <span className="font-medium text-foreground">
                      {job.percent_human ?? "0%"}
                    </span>
                    <span>
                      {job.written_human ?? "0 B"}
                      {job.total_size ? ` / ${job.total_human ?? ""}` : ""}
                    </span>
                    <span>{job.speed_human ?? "0 B/s"}</span>
                    {job.status === "paused" &&
                      job.pause_reason === "stream" && (
                        <span className="font-medium text-amber-600 dark:text-amber-400">
                          Paused while streaming (auto-resumes)
                        </span>
                      )}
                    {job.error && (
                      <span className="text-destructive">{job.error}</span>
                    )}
                  </div>
                </CardContent>

                <CardFooter className="flex-nowrap gap-1.5 md:flex-wrap md:gap-2">
                  {(job.status === "queued" ||
                    job.status === "downloading" ||
                    job.status === "paused") && (
                    <Button
                      size="sm"
                      variant="destructive"
                      className="h-7 px-2 text-xs md:h-8 md:px-3 md:text-sm"
                      disabled={isBusy}
                      onClick={() => runAction(job, "cancel")}
                    >
                      <XCircle className="size-3.5 md:size-4" />
                      Cancel
                    </Button>
                  )}

                  {job.status === "completed" && (
                    <>
                      {job.rel_path && (
                        <Button
                          asChild
                          size="sm"
                          variant="default"
                          className="h-7 gap-1 px-2 text-xs md:h-8 md:gap-1.5 md:px-3 md:text-sm"
                        >
                          <a
                            href={`#/preview?path=${encodeURIComponent(job.rel_path)}&next=${encodeURIComponent("#/downloads")}`}
                          >
                            <Play className="size-3.5 md:size-4" />
                            Watch
                          </a>
                        </Button>
                      )}
                      {job.in_library && job.show_slug ? (
                        <Button
                          asChild
                          size="sm"
                          variant="outline"
                          className="h-7 gap-1 px-2 text-xs md:h-8 md:gap-1.5 md:px-3 md:text-sm"
                        >
                          <a
                            href={`#/library/series/${encodeURIComponent(job.show_slug)}`}
                          >
                            <Library className="size-3.5 md:size-4" />
                            <span>
                              <span className="hidden md:inline">In </span>Library
                            </span>
                          </a>
                        </Button>
                      ) : (
                        job.item_slug && (
                          <Button
                            size="sm"
                            variant="outline"
                            className="h-7 gap-1 px-2 text-xs md:h-8 md:gap-1.5 md:px-3 md:text-sm"
                            disabled={isBusy}
                            onClick={() => addCompletedToLibrary(job)}
                          >
                            <BookmarkPlus className="size-3.5 md:size-4" />
                            <span>
                              Add<span className="hidden md:inline"> to Library</span>
                            </span>
                          </Button>
                        )
                      )}
                      <Button
                        size="sm"
                        variant="secondary"
                        className="h-7 px-2 text-xs md:h-8 md:px-3 md:text-sm"
                        disabled={isBusy}
                        onClick={() => runAction(job, "dismiss")}
                      >
                        Dismiss
                      </Button>

                      <AlertDialog>
                        <AlertDialogTrigger asChild>
                          <Button
                            size="sm"
                            variant="destructive"
                            className="h-7 gap-1 px-2 text-xs md:h-8 md:gap-1.5 md:px-3 md:text-sm"
                            disabled={isBusy}
                          >
                            <Trash2 className="size-3.5 md:size-4" />
                            <span>
                              Delete<span className="hidden md:inline"> File</span>
                            </span>
                          </Button>
                        </AlertDialogTrigger>
                        <AlertDialogContent>
                          <AlertDialogHeader>
                            <AlertDialogTitle>Delete file?</AlertDialogTitle>
                            <AlertDialogDescription>
                              This removes the download entry and deletes{" "}
                              <code className="rounded bg-muted px-1 py-0.5 text-xs">
                                {job.slug_filename || job.token}
                              </code>{" "}
                              from disk. This cannot be undone.
                            </AlertDialogDescription>
                          </AlertDialogHeader>
                          <AlertDialogFooter>
                            <AlertDialogCancel>Cancel</AlertDialogCancel>
                            <AlertDialogAction
                              onClick={() => runAction(job, "delete")}
                            >
                              Delete File
                            </AlertDialogAction>
                          </AlertDialogFooter>
                        </AlertDialogContent>
                      </AlertDialog>
                    </>
                  )}

                  {isStopped && (
                    <>
                      <Button
                        size="sm"
                        className="h-7 gap-1 px-2 text-xs md:h-8 md:gap-1.5 md:px-3 md:text-sm"
                        disabled={isBusy}
                        onClick={() => runAction(job, "resume")}
                      >
                        <RotateCcw className="size-3.5 md:size-4" />
                        Resume
                      </Button>
                      <Button
                        size="sm"
                        variant="destructive"
                        className="h-7 gap-1 px-2 text-xs md:h-8 md:gap-1.5 md:px-3 md:text-sm"
                        disabled={isBusy}
                        onClick={() => runAction(job, "delete")}
                      >
                        <Trash2 className="size-3.5 md:size-4" />
                        Delete
                      </Button>
                    </>
                  )}
                </CardFooter>
              </Card>
            );
          })
        )}
      </div>
    </div>
  );
}
