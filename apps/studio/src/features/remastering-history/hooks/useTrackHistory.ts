"use client";

import { useState, useEffect, useCallback, useRef } from "react";
import { useAuth } from "@/features/auth";
import {
  fetchUserTracks,
  deleteTrack,
  type Track,
  type TrackFilterStatus,
} from "@/features/tracks";
import { getLibraryMasterDownloadUrl } from "@/adapters/api/library";

export interface UseTrackHistoryOptions {
  initialPageSize?: number;
  initialFilter?: TrackFilterStatus;
}

export function useTrackHistory({
  initialPageSize = 10,
  initialFilter = "all",
}: UseTrackHistoryOptions = {}) {
  const { user } = useAuth();

  const [tracks, setTracks] = useState<Track[]>([]);
  const [totalCount, setTotalCount] = useState(0);
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(initialPageSize);
  const [filter, setFilter] = useState<TrackFilterStatus>(initialFilter);
  const [search, setSearch] = useState("");
  const [debouncedSearch, setDebouncedSearch] = useState("");
  const [isLoading, setIsLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // Debounce search query 350ms
  const searchTimeoutRef = useRef<NodeJS.Timeout | null>(null);
  const handleSearchChange = useCallback((value: string) => {
    setSearch(value);
    if (searchTimeoutRef.current) clearTimeout(searchTimeoutRef.current);
    searchTimeoutRef.current = setTimeout(() => {
      setDebouncedSearch(value);
      setPage(1); // reset to page 1 on new search
    }, 350);
  }, []);

  const loadTracks = useCallback(async () => {
    if (!user) {
      setTracks([]);
      setTotalCount(0);
      return;
    }
    setIsLoading(true);
    setError(null);
    try {
      const res = await fetchUserTracks(user.id, {
        page,
        pageSize,
        search: debouncedSearch.trim() || undefined,
        filter,
      });

      let items = res.items;
      if (filter === "draft") {
        items = items.filter(
          (t) => t.status !== "completed" && (!t.masters || t.masters.length === 0)
        );
      } else if (filter === "completed") {
        items = items.filter(
          (t) => t.status === "completed" || Boolean(t.masters && t.masters.length > 0)
        );
      }

      setTracks(items);
      setTotalCount(filter === "all" ? res.totalCount : items.length);
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Error al cargar el historial";
      setError(msg);
    } finally {
      setIsLoading(false);
    }
  }, [user, page, pageSize, debouncedSearch, filter]);

  useEffect(() => {
    // Kick the load off from a promise callback: `loadTracks` raises its loading flag
    // before awaiting the request, and starting it synchronously here would make the
    // effect write state during its own body.
    void Promise.resolve().then(loadTracks);
  }, [loadTracks]);

  const handleFilterChange = useCallback((newFilter: TrackFilterStatus) => {
    setFilter(newFilter);
    setPage(1);
  }, []);

  const handlePageChange = useCallback((newPage: number) => {
    setPage(newPage);
  }, []);

  const handlePageSizeChange = useCallback((newPageSize: number) => {
    setPageSize(newPageSize);
    setPage(1);
  }, []);

  const handleDeleteTrack = useCallback(
    async (track: Track) => {
      if (!user) return;
      try {
        await deleteTrack(track.id, track.storage_path);
        // Refresh or optimistically remove
        setTracks((prev) => prev.filter((t) => t.id !== track.id));
        setTotalCount((prev) => Math.max(0, prev - 1));
      } catch (err) {
        const msg = err instanceof Error ? err.message : "Error al eliminar la canción";
        throw new Error(msg);
      }
    },
    [user],
  );

  const handleDownloadMaster = useCallback(
    async (storagePath: string, filename: string) => {
      try {
        // The backend signs it after its admin gate (S2); the URL saves the
        // file as an attachment, so the studio view is never replaced.
        const { url } = await getLibraryMasterDownloadUrl(storagePath, filename);
        if (typeof document !== "undefined") {
          const a = document.createElement("a");
          a.href = url;
          a.download = filename;
          a.rel = "noopener";
          document.body.appendChild(a);
          a.click();
          document.body.removeChild(a);
        }
      } catch (err) {
        console.error("Error downloading master:", err);
      }
    },
    [],
  );

  return {
    tracks,
    totalCount,
    page,
    pageSize,
    filter,
    search,
    isLoading,
    error,
    handleSearchChange,
    handleFilterChange,
    handlePageChange,
    handlePageSizeChange,
    handleDeleteTrack,
    handleDownloadMaster,
    refresh: loadTracks,
  };
}
