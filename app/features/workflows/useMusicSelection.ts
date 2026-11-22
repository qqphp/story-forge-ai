import { useEffect, useRef, useState } from "react";
import { API_BASE } from "@/app/lib/api";
import type { BackgroundMusic } from "@/app/features/shared/types";

type SavedMusic = Pick<BackgroundMusic, "id" | "name">;
export type MusicChoice = Pick<BackgroundMusic, "id" | "name" | "category">;

export function useMusicSelection(connected: boolean, savedMusic?: SavedMusic | null) {
  const [music, setMusic] = useState<BackgroundMusic[]>([]);
  const [musicId, selectMusic] = useState(savedMusic?.id || "");
  const [loaded, setLoaded] = useState(false);
  const touched = useRef(false);
  const useDefault = savedMusic === undefined;
  useEffect(() => {
    if (!connected) return;
    const controller = new AbortController();
    const fetchPage = async (page: number): Promise<{ items: BackgroundMusic[]; total: number; default_item: BackgroundMusic | null }> => {
      const response = await fetch(`${API_BASE}/api/background-music?page_size=50&page=${page}`, { signal: controller.signal });
      if (!response.ok) throw new Error();
      return response.json();
    };
    const load = async () => {
      const first = await fetchPage(1);
      const items = [...first.items];
      if (!useDefault) {
        for (let page = 2; page <= Math.ceil(first.total / 50); page++) {
          items.push(...(await fetchPage(page)).items);
        }
      }
      if (controller.signal.aborted) return;
      const byId = new Map(items.map(item => [item.id, item]));
      if (first.default_item && !byId.has(first.default_item.id)) {
        byId.set(first.default_item.id, first.default_item);
      }
      setMusic([...byId.values()]);
      if (useDefault && !touched.current) selectMusic(first.default_item?.id || "");
    };
    load().catch(() => {}).finally(() => { if (!controller.signal.aborted) setLoaded(true); });
    return () => controller.abort();
  }, [connected, useDefault]);
  const setMusicId = (id: string) => { touched.current = true; selectMusic(id); };
  const choices: MusicChoice[] = savedMusic && !music.some(item => item.id === savedMusic.id)
    ? [{ ...savedMusic, category: "作品已保存" }, ...music] : music;
  return { music: choices, musicId, setMusicId, musicLoading: connected && !loaded };
}
