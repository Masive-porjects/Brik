/**
 * Identity-scoped primitives for authorized media.
 *
 * Two things must never survive a change of signed-in user:
 *
 * 1. An object URL minted for the previous user's audio. {@link revokeObjectUrl}
 *    is the single release primitive; stores and caches call it when they drop
 *    a source.
 * 2. A media fetch that started under the previous identity. The epoch below is
 *    bumped by `purgeUserScopedState()` on sign-out and on a user switch; every
 *    fetch captures the epoch it started with and refuses to publish a blob
 *    whose epoch no longer matches.
 *
 * This module is deliberately dependency-free. `adapters/api/client.ts` imports
 * `lib/purgeUserState`, which imports this module, while `authMedia` imports
 * `client`; keeping the counter and the revoker here is what prevents a cycle.
 */

let identityEpoch = 0;
type IdentityEpochListener = () => void;
const identityEpochListeners = new Set<IdentityEpochListener>();

/** The epoch a media fetch must still match before publishing its blob. */
export function currentMediaIdentityEpoch(): number {
  return identityEpoch;
}

/** Observe identity purges without creating a second identity source. */
export function subscribeMediaIdentityEpoch(
  listener: IdentityEpochListener,
): () => void {
  identityEpochListeners.add(listener);
  return () => {
    identityEpochListeners.delete(listener);
  };
}

/** Invalidate every media fetch that started under the previous identity. */
export function bumpMediaIdentityEpoch(): number {
  identityEpoch += 1;
  for (const listener of [...identityEpochListeners]) {
    listener();
  }
  return identityEpoch;
}

/**
 * Release a local object URL.
 *
 * Only `blob:` URLs are revocable, and releasing one twice is a no-op, so
 * callers may revoke defensively without tracking ownership.
 */
export function revokeObjectUrl(objectUrl: string | null | undefined): void {
  if (objectUrl && objectUrl.startsWith("blob:")) {
    URL.revokeObjectURL(objectUrl);
  }
}
