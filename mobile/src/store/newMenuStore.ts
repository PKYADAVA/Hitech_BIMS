/**
 * The entries each user has picked for the New button, one choice per bar (Home and each module),
 * kept on this phone. A bar with nothing kept shows the everyday entries.
 */
import AsyncStorage from "@react-native-async-storage/async-storage";
import { create } from "zustand";

const keyFor = (user: string) => `new_menu:${user}`;

interface NewMenuState {
  user: string | null;
  picks: Record<string, string[]>;
  load: (user: string) => Promise<void>;
  /** Keeps a bar's picks; none given puts the everyday entries back. */
  choose: (bar: string, keys?: string[]) => void;
}

export const useNewMenuStore = create<NewMenuState>((set, get) => ({
  user: null,
  picks: {},
  load: async (user) => {
    if (get().user === user) return;
    // Cleared first, so one person is never shown the last one's buttons.
    set({ user, picks: {} });
    try {
      const raw = await AsyncStorage.getItem(keyFor(user));
      // Anything picked while this was being read wins.
      if (raw && get().user === user) set({ picks: { ...JSON.parse(raw), ...get().picks } });
    } catch {
      // Unreadable: the everyday entries stand.
    }
  },
  choose: (bar, keys) => {
    const picks = { ...get().picks };
    if (keys) picks[bar] = keys;
    else delete picks[bar];
    set({ picks });
    const user = get().user;
    if (user) AsyncStorage.setItem(keyFor(user), JSON.stringify(picks)).catch(() => {});
  },
}));
