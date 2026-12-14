"use client";

import ModuleDock, { type ModuleDockProps } from "./ModuleDock";
import MobileBottomBar, { type DeliveryControls } from "./MobileBottomBar";
import { useMobileShell } from "@/shared/hooks/useMobileShell";

interface ModuleNavigatorProps extends ModuleDockProps {
  /**
   * The delivery state the floating "Entrega" button edits. When given, the
   * mobile bar shows an "Entrega" item; the desktop dock ignores it.
   */
  delivery?: DeliveryControls;
}

/**
 * The studio's module navigator: the floating ModuleDock, or the 56px bottom
 * bar when the mobile shell is on (flag + mobile context). Both receive the
 * same onSelect handler, so a tap does exactly what a dock click does.
 */
export default function ModuleNavigator({ delivery, ...dockProps }: ModuleNavigatorProps) {
  const mobileShell = useMobileShell();
  if (mobileShell) {
    return (
      <MobileBottomBar activeTab={dockProps.activeTab} onSelect={dockProps.onSelect} delivery={delivery} />
    );
  }
  return <ModuleDock {...dockProps} />;
}
