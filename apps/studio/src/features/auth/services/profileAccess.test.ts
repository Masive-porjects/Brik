import { describe, expect, it, vi } from 'vitest';

import {
  deriveRole,
  isAdminOnServer,
  isEmailTakenByOtherUser,
  PROVISIONED_ROLE,
  roleAccess,
} from '@/features/auth/services/profileAccess';

/** Minimal stand-in for the slice of the Supabase client these helpers use. */
function rpcClient(result: { data: unknown; error: { message: string } | null }) {
  return { rpc: vi.fn().mockResolvedValue(result) };
}

describe('deriveRole (Bloque 3B S3)', () => {
  it('trusts the profile role from the database', () => {
    expect(deriveRole('admin', undefined)).toBe('admin');
    expect(deriveRole('ADMIN', undefined)).toBe('admin');
    expect(deriveRole('user', 'admin')).toBe('user');
  });

  it('falls back to app_metadata, which only the server can write', () => {
    expect(deriveRole(null, 'admin')).toBe('admin');
  });

  it('never reads a role from user-editable metadata', () => {
    // deriveRole has no user_metadata input at all: anything else is "user".
    expect(deriveRole(undefined, undefined)).toBe('user');
    expect(deriveRole('superuser', 'root')).toBe('user');
  });

  it('a self-provisioned profile is always a plain user', () => {
    expect(PROVISIONED_ROLE).toBe('user');
  });
});

describe('isEmailTakenByOtherUser (Bloque 3B S3)', () => {
  it('asks the SECURITY DEFINER function instead of reading other profiles', async () => {
    const client = rpcClient({ data: true, error: null });

    await expect(isEmailTakenByOtherUser(client, 'a@x.test')).resolves.toBe(true);
    expect(client.rpc).toHaveBeenCalledWith('email_taken_by_other_user', {
      p_email: 'a@x.test',
    });
  });

  it('is false when no other profile has the email', async () => {
    await expect(
      isEmailTakenByOtherUser(rpcClient({ data: false, error: null }), 'a@x.test')
    ).resolves.toBe(false);
  });

  it('keeps the previous failure behaviour: an error is not a collision', async () => {
    const warn = vi.spyOn(console, 'warn').mockImplementation(() => {});
    await expect(
      isEmailTakenByOtherUser(rpcClient({ data: null, error: { message: 'boom' } }), 'a@x.test')
    ).resolves.toBe(false);
    expect(warn).toHaveBeenCalled();
    warn.mockRestore();
  });
});

describe('isAdminOnServer (Bloque 3B S3)', () => {
  it('asks public.is_admin()', async () => {
    const client = rpcClient({ data: true, error: null });

    await expect(isAdminOnServer(client)).resolves.toBe(true);
    expect(client.rpc).toHaveBeenCalledWith('is_admin');
  });

  it('is false on any error or non-boolean answer', async () => {
    await expect(isAdminOnServer(rpcClient({ data: null, error: { message: 'x' } }))).resolves.toBe(false);
    await expect(isAdminOnServer(rpcClient({ data: 'yes', error: null }))).resolves.toBe(false);
  });
});

describe('role access (two roles)', () => {
  it('an admin has full access', () => {
    expect(roleAccess('admin')).toEqual({ isAdmin: true });
  });

  it('a user has no admin access', () => {
    expect(roleAccess('user')).toEqual({ isAdmin: false });
  });
});
