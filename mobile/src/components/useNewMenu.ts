import { useEffect } from "react";

import { NewChoice, NewMenu } from "@/components/NewSheet";
import { pickNew } from "@/domain/newEntries";
import { useAuthStore } from "@/store/authStore";
import { useNewMenuStore } from "@/store/newMenuStore";

/** One bar's New button: what it can offer, what it shows, and how the user changes that. */
export function useNewMenu(bar: string, choices: NewChoice[], everyday: string[]): NewMenu {
  const user = useAuthStore((s) => s.user?.id);
  const load = useNewMenuStore((s) => s.load);
  const picked = useNewMenuStore((s) => s.picks[bar]);
  const choose = useNewMenuStore((s) => s.choose);
  useEffect(() => {
    if (user != null) void load(String(user));
  }, [user, load]);
  return { choices, shown: pickNew(choices, everyday, picked), choose: (keys) => choose(bar, keys) };
}
