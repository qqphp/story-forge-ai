export function ChapterOption({ value, onChange }: { value: boolean; onChange: (value: boolean) => void }) {
  return <label className={`local-cover-option${value ? " selected" : ""}`}>
    <input type="checkbox" checked={value} onChange={event => onChange(event.target.checked)}/>
    <span><b>生成章节</b><small>按解说内容生成最多 5 章、每个标题 2～6 字；视频顶部用暗色透明条展示全部章节和播放进度。</small></span>
    <i>{value ? "已启用" : "选填"}</i>
  </label>;
}
