import type { PromptTemplate, VideoRatio } from "@/app/features/shared/types";

export function videoRatioError(ratios: VideoRatio[], cover: PromptTemplate | undefined, localCover: boolean) {
  if (!ratios.length) return "请至少选择一种视频比例";
  if (localCover) return "";
  if (!cover) return "请选择封面提示词或启用本地生成封面";
  const missing = ["1:1", ...ratios].filter(ratio => !cover.image_sizes?.includes(ratio));
  return missing.length ? `所选封面提示词缺少比例：${missing.join("、")}，请补齐封面比例或启用本地生成封面` : "";
}

export function VideoRatioPicker({ value, onChange, cover, localCover }: {
  value: VideoRatio[]; onChange: (value: VideoRatio[]) => void; cover?: PromptTemplate; localCover: boolean;
}) {
  const error = videoRatioError(value, cover, localCover);
  return <fieldset className="image-size-picker"><legend>视频生成比例 <em>*</em></legend>
    <p>可多选；每种比例生成一条视频，背景使用对应比例的封面。</p>
    <div><section><b>生成比例</b><div>{(["16:9", "9:16", "3:4", "4:3"] as const).map(ratio => <label key={ratio}>
      <input type="checkbox" checked={value.includes(ratio)} onChange={event => onChange(event.target.checked ? [...value, ratio] : value.filter(item => item !== ratio))}/><span>{ratio}</span>
    </label>)}</div></section></div>
    {error && <p className="settings-error" role="alert">{error}</p>}
  </fieldset>;
}
