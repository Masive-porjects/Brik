/**
 * sessionStorage key of the shared license key (`X-License-Key`).
 *
 * It is not an identity, but it grants privileges, so it is identity-scoped:
 * `purgeUserScopedState()` removes it on sign-out and on a user switch.
 */
export const LICENSE_KEY_STORAGE_KEY = "waveai_license_key";
