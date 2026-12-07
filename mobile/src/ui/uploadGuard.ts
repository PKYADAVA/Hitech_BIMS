import { usePermissionsStore } from "@/store/permissionsStore";
import { notify } from "@/ui/confirm";

/**
 * Whether this screen may attach a file, saying so when it may not.
 *
 * The server refuses a file from anyone without the Upload tick, so a screen
 * that opened the camera or the file picker anyway let the user pick, save and
 * only then be told no. Called first in each attach button.
 */
export function mayAttach(resourceKey: string): boolean {
  if (usePermissionsStore.getState().canUpload(resourceKey)) return true;
  notify(
    "Upload not allowed",
    "Your role does not have the Upload right on this screen, so no file can be attached. " +
      "Ask an administrator to tick Upload for it."
  );
  return false;
}
