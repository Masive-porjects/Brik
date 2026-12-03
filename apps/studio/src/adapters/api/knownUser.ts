/**
 * The id of the user the browser knows is signed in, readable outside React.
 *
 * `AuthContext` writes it whenever the auth state resolves or changes; the API
 * client reads it to tell "nobody is signed in" (send anonymously) apart from
 * "a signed-in user whose session cannot be read right now" (refuse, never go
 * out anonymously). `null` means no known user (guest or local dev).
 */
let knownUserId: string | null = null;

export function setKnownUserId(userId: string | null): void {
  knownUserId = userId;
}

export function getKnownUserId(): string | null {
  return knownUserId;
}
