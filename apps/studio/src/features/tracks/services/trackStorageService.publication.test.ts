/**
 * RB-6 publication gate for master consumers.
 *
 * A row that is not published must never be discovered by the library queries
 * or signed for download. Published rows keep the existing download contract.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';

const state = vi.hoisted(() => ({
  from: [] as string[],
  filters: [] as Array<[string, unknown]>,
  insertPayload: null as Record<string, unknown> | null,
  signedPaths: [] as string[],
}));

type QueryResult = { data: unknown; count?: number; error: null };

interface QueryBuilder {
  select: () => QueryBuilder;
  eq: (column: string, value: unknown) => QueryBuilder;
  neq: (column: string, value: unknown) => QueryBuilder;
  or: () => QueryBuilder;
  order: () => QueryBuilder;
  limit: () => QueryBuilder;
  range: () => Promise<QueryResult>;
  maybeSingle: () => Promise<QueryResult>;
  insert: (payload: Record<string, unknown>) => QueryBuilder;
  single: () => Promise<QueryResult>;
  then: (resolve: (value: QueryResult) => unknown) => Promise<unknown>;
}

function makeBuilder() {
  const builder: QueryBuilder = {
    select: () => builder,
    eq: (column: string, value: unknown) => {
      state.filters.push([column, value]);
      return builder;
    },
    neq: (column: string, value: unknown) => {
      state.filters.push([column, value]);
      return builder;
    },
    or: () => builder,
    order: () => builder,
    limit: () => builder,
    range: async () => ({ data: [], count: 0, error: null }) as QueryResult,
    maybeSingle: async () => ({ data: null, error: null }) as QueryResult,
    insert: (payload: Record<string, unknown>) => {
      state.insertPayload = payload;
      return builder;
    },
    single: async () => ({ data: state.insertPayload, error: null }) as QueryResult,
    then: (resolve: (value: QueryResult) => unknown) =>
      Promise.resolve(resolve({ data: [], error: null } as QueryResult)),
  };
  return builder;
}

vi.mock('@/lib/supabase/client', () => ({
  createClient: () => ({
    from: (table: string) => {
      state.from.push(table);
      return makeBuilder();
    },
    storage: {
      from: () => ({
        createSignedUrl: async (path: string) => {
          state.signedPaths.push(path);
          return { data: { signedUrl: 'https://signed.example/master.wav' }, error: null };
        },
      }),
    },
  }),
}));

import {
  createMasterRecord,
  fetchTrackMasters,
  fetchUserTracks,
  getPublishedMasterSignedUrl,
} from '@/features/tracks/services/trackStorageService';
import type { MasterRecord } from '@/features/tracks/types';

function master(status: string | null): MasterRecord {
  return {
    id: 'm1',
    track_id: 't1',
    user_id: 'u1',
    storage_path: 'u1/t1/master.wav',
    format: 'wav',
    file_size_bytes: 10,
    integrated_lufs: null,
    true_peak_db: null,
    parameters_applied: {},
    preset_name: null,
    created_at: '2026-01-01T00:00:00Z',
    status,
  };
}

beforeEach(() => {
  state.from = [];
  state.filters = [];
  state.insertPayload = null;
  state.signedPaths = [];
});

describe('master publication gate', () => {
  it('D17 filters unpublished masters out of the paginated library join', async () => {
    await fetchUserTracks('u1');
    expect(state.filters).toContainEqual(['masters.status', 'completed']);
  });

  it('D18 refuses to sign a pending master', async () => {
    await expect(getPublishedMasterSignedUrl(master(null))).rejects.toThrow(
      'Master is not published'
    );
    expect(state.signedPaths).toEqual([]);
  });

  it('D19 signs a published master with the existing storage contract', async () => {
    const url = await getPublishedMasterSignedUrl(master('completed'));
    expect(url).toBe('https://signed.example/master.wav');
    expect(state.signedPaths).toEqual(['u1/t1/master.wav']);
  });

  it('D20 applies the same published-only rule to direct master queries', async () => {
    await fetchTrackMasters('t1');
    expect(state.filters).toContainEqual(['track_id', 't1']);
    expect(state.filters).toContainEqual(['status', 'completed']);
  });

  it('E24 keeps the insert-only contract and marks new records published', async () => {
    await createMasterRecord('u1', {
      id: 'm1',
      track_id: 't1',
      storage_path: 'u1/t1/master.wav',
      format: 'wav',
      file_size_bytes: 10,
      parameters_applied: {},
      preset_name: null,
    });
    expect(state.insertPayload?.status).toBe('completed');
    expect(state.insertPayload).not.toHaveProperty('upsert');
  });
});
