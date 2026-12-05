/**
 * trackStorageService — the original of an older library track.
 *
 * Bloque 3B S7: the client never resolves audio by its storage key. A track
 * whose original is in R2 (`r2:` path) already is a project, opened from the
 * projects list, so it is not signed here. Older rows (no `r2:` prefix) are
 * still signed by Supabase Storage, read-only.
 */
import { describe, it, expect, vi, beforeEach } from 'vitest';

const { mockCreateSignedUrl, mockApiClient } = vi.hoisted(() => ({
  mockCreateSignedUrl: vi.fn(),
  mockApiClient: vi.fn(),
}));

vi.mock('@/lib/supabase/client', () => ({
  createClient: () => ({
    storage: { from: () => ({ createSignedUrl: mockCreateSignedUrl }) },
  }),
}));
vi.mock('@/adapters/api/client', () => new Proxy({}, { get: () => mockApiClient }));

import { getOriginalSignedUrl } from '@/features/tracks/services/trackStorageService';

beforeEach(() => {
  mockCreateSignedUrl.mockReset();
  mockApiClient.mockReset();
});

describe('getOriginalSignedUrl', () => {
  it('keeps Supabase Storage for older rows', async () => {
    mockCreateSignedUrl.mockResolvedValue({
      data: { signedUrl: 'https://supa.example/s' },
      error: null,
    });

    const url = await getOriginalSignedUrl('u1/track-1.wav');

    expect(url).toBe('https://supa.example/s');
    expect(mockCreateSignedUrl).toHaveBeenCalledWith('u1/track-1.wav', 3600);
  });

  it('never resolves an R2 original by its key: it points to the projects list', async () => {
    await expect(
      getOriginalSignedUrl('r2:scope/projects/p-1/original/a-1.wav'),
    ).rejects.toThrow(/projects list/);
    expect(mockApiClient).not.toHaveBeenCalled();
    expect(mockCreateSignedUrl).not.toHaveBeenCalled();
  });
});
