export type DownloadStatus =
  | "queued"
  | "downloading"
  | "paused"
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
  pause_reason?: string | null;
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
  downloaded?: boolean;
  local_count?: number;
  rel_path?: string | null;
}

export interface SearchResponse {
  total: number;
  limit: number;
  offset: number;
  in_library: boolean;
  items: SearchItem[];
}

export interface EpisodeItem {
  id?: string | null;
  season_num: number;
  episode_num: number;
  title: string;
  container_extension?: string | null;
  duration?: string | number | null;
  air_date?: string | null;
  plot?: string | null;
  rating?: string | number | null;
  downloaded?: boolean;
  rel_path?: string | null;
}

export interface ShowDetailsResponse extends SearchItem {
  seasons: number[];
  season_count: number;
  episode_count: number;
  episodes?: EpisodeItem[];
}

export interface ShowEpisodesResponse {
  show: ShowDetailsResponse;
  season: number | null;
  seasons: number[];
  season_count: number;
  episode_count: number;
  episodes: EpisodeItem[];
}

export interface LibraryEpisodeSearchHit {
  show_slug?: string;
  slug?: string;
  show_name?: string;
  name?: string;
  season_num: number;
  episode_num: number;
  title: string;
  air_date?: string | null;
  plot?: string | null;
  duration?: string | number | null;
}

export interface LibraryEpisodeSearchResponse {
  query: string;
  total: number;
  limit: number;
  offset: number;
  items: LibraryEpisodeSearchHit[];
}

export interface LiveCategory {
  id: string;
  name: string;
  content_type: string;
}

export interface LiveChannel {
  id: string;
  name: string;
  content_type: string;
  category?: string | null;
  category_name?: string | null;
  cover_url?: string | null;
  stream_icon?: string | null;
}

export interface LiveListResponse {
  total: number;
  limit: number;
  offset: number;
  items: LiveChannel[];
}

export interface LiveStreamOption {
  title: string;
  token: string;
  stream_url: string;
  preview_url: string;
}

export interface LiveStreamDetailsResponse {
  id: string;
  name: string;
  content_type: string;
  cover_url?: string | null;
  streams: LiveStreamOption[];
}

export interface OrphanItem {
  slug?: string;
  filename?: string;
  rel_path: string;
  show_slug?: string;
  content_type?: string;
  guessed_type?: string;
  proposed_rel_path?: string;
  can_import?: boolean;
  reason?: string;
  size?: number;
}

export interface OrphansResponse {
  total: number;
  items: OrphanItem[];
}
