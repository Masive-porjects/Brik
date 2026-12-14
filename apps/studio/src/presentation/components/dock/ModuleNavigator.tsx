"use client";

import ModuleDock, { type ModuleDockProps } from "./ModuleDock";
import MobileBottomBar from "./MobileBottomBar";
import { useMobileShell } from "@/shared/hooks/useMobileShell";

/**
 * The studio's module navigator: the floating ModuleDock, or the 56px bottom
 * bar when the mobile shell is on (flag + mobile context). Both receive the
 * same onSelect handler, so a tap does exactly what a dock click does.
 */
export default function ModuleNavigator(props: ModuleDockProps) {
  const mobileShell = useMobileShell();
  if (mobileShell) {
    return <MobileBottomBar activeTab={props.activeTab} onSelect={props.onSelect} />;
  }
  return <ModuleDock {...props} />;
}
