/** The mobile shell ships dark until NEXT_PUBLIC_MOBILE_SHELL is exactly "1". */
export function isMobileShellEnabled(): boolean {
  return process.env.NEXT_PUBLIC_MOBILE_SHELL === "1";
}
