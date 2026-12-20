export type DownloadStatus =
  | "queued"
  | "downloading"
  | "completed"
  | "cancelled"
  | "failed"
  | string;

export interface DownloadJob {
  token: string;
  slug_filename?: string;
  status: DownloadStatus;
  total_size?: number | null;
  bytes_written?: number | null;
  resumed_from?: number | null;
  done_bytes?: number;
  percent?: number;
  percent_human?: string;
  written_human?: string;
  total_human?: string;
  speed_bps?: number | null;
  speed_human?: string;
  item_slug?: string;
  show_slug?: string;
  rel_path?: string;
  in_library?: boolean;
  error?: string | null;
}

export interface DownloadsEventPayload {
  downloads: DownloadJob[];
}
