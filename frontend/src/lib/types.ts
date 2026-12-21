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

export type FacetField =
  | "categories"
  | "genres"
  | "directors"
  | "cast"
  | "years";

export interface FacetValue {
  value: string;
  count: number;
}

export interface FacetListResponse {
  field: FacetField;
  type: string;
  in_library: boolean;
  total: number;
  limit: number;
  offset: number;
  items: FacetValue[];
}

export interface SearchItem {
  id: string;
  slug: string;
  name: string;
  content_type: "series" | "vod" | string;
  category?: string | null;
  plot?: string | null;
  cast?: string | null;
  director?: string | null;
  genre?: string | null;
  release_date?: string | null;
  year?: number | null;
  rating?: string | number | null;
  cover_url?: string | null;
  in_library?: boolean;
}

export interface SearchResponse {
  total: number;
  limit: number;
  offset: number;
  in_library: boolean;
  items: SearchItem[];
}
