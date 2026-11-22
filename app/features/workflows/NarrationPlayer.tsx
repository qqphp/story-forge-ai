/* eslint-disable jsx-a11y/media-has-caption */

import type { NarrationAsset } from "@/app/features/shared/types";
import { API_BASE as API } from "@/app/lib/api";

export function NarrationPlayer({ audio, revision }: { audio: NarrationAsset; revision: number }) {
  const tracks = [{ url: audio.original_url || audio.url, title: audio.original_url ? "原始配音" : "配音" }];
  if (audio.original_url && audio.original_url !== audio.url) {
    tracks.push({ url: audio.url, title: "含背景音乐" });
  }
  return <div className="narration-versions">
    {tracks.map(({ url, title }) => <div key={url} className="narration-version">
      <b>{title}</b>
      <audio controls preload="none" aria-label={title} src={`${API}${url}?v=${revision}`}/>
      <a className="narration-download" href={`${API}${url}`} download aria-label={`下载${title}`}>
        <span aria-hidden="true">↓</span> 下载
      </a>
    </div>)}
  </div>;
}
