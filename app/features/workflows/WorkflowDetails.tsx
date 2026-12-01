import { useState } from "react";
import type { CreationParams, Workflow } from "@/app/features/shared/types";

function publishingTitle(task:Workflow) {
  return task.video_title?.trim()||`《${task.book_title.replace(/^《([\s\S]*)》$/,"$1")}》`;
}

export function turboPushJson(task:Workflow, path:string) {
  return JSON.stringify({files:[path],title:publishingTitle(task),desc:task.description||""},null,2);
}

export function WorkflowDetails({task}:{task:Workflow}) {
  const [message,setMessage]=useState(""); const [manual,setManual]=useState("");
  const params:CreationParams=task.creation_params||task;
  const value=(input:unknown)=>input===undefined?"未记录":input===null||input===""?"未填写":String(input);
  const copy=async(path:string)=>{
    const json=turboPushJson(task,path);setManual("");setMessage("");
    try{await navigator.clipboard.writeText(json);setMessage("JSON 已复制")}
    catch{setManual(json);setMessage("无法访问剪贴板，请手动复制下方 JSON。")}
  };
  const rows=[
    ["书籍名称",value(params.book_title)],["作者",value(params.author)],["版本",value(params.edition)],
    ["本地生成封面",params.local_cover===undefined?"未记录":params.local_cover?"已启用":"未启用"],
    ["视频生成比例",params.video_ratios?.join("、")||"16:9、9:16"],
    ["生成章节",params.generate_chapters?"已启用":"未启用"],
    ["配音音色",params.voices?.join("、")||"未记录"],["语速",params.speech_rate===undefined?"未记录":`${params.speech_rate>0?"+":""}${params.speech_rate}%`],
    ["说话风格",params.speech_style||"自动"],["角色",params.speech_role||"不指定"],
    ["背景音乐",params.background_music===undefined?"未记录":params.background_music?.name||"不使用"],
    ["音乐音量",value(params.background_music_volume)],["淡入时间",params.background_music_fade_in===undefined?"未记录":`${params.background_music_fade_in} 秒`],
    ["淡出时间",params.background_music_fade_out===undefined?"未记录":`${params.background_music_fade_out} 秒`],
  ];
  return <div className="workflow-details">
    <section className="result-section creation-details"><h3>作品参数</h3>
      {!task.creation_params&&<p className="history-note">此作品为历史记录，部分参数可能未保存。以下展示当前保存值。</p>}
      <dl className="creation-grid">{rows.map(([label,text])=><div key={label}><dt>{label}</dt><dd>{text}</dd></div>)}</dl>
      {([['writing_prompts','分享稿提示词'],['cover_prompts','封面提示词']] as const).map(([key,label])=><div className="creation-prompts" key={key}><h4>{label}</h4>
        {params[key]?.length?params[key]?.map(prompt=><details key={prompt.id}><summary>{prompt.name}{prompt.duration_minutes?` · ${prompt.duration_minutes} 分钟`:""}{key==="cover_prompts"&&prompt.image_sizes?.length?` · ${prompt.image_sizes.join("、")}`:""}</summary><p>{prompt.text}</p>{prompt.steps?.map((step,index)=><details key={step.id}><summary>{index+1}. {step.name}</summary><p>{step.text}</p></details>)}</details>):<p>未记录</p>}
      </div>)}
    </section>
    <section className="result-section turbopush-details"><h3>TurboPush</h3><p className="history-note">多平台内容发布工具 · 每条视频单独复制 JSON</p>
      <dl><dt>视频标题</dt><dd>{publishingTitle(task)}</dd><dt>视频简介</dt><dd>{task.description||"未记录"}</dd></dl>
      <div className="turbopush-videos">{task.videos?.length?task.videos.map(video=><article key={video.url}>
        <b>{video.video_ratio||(video.orientation==="landscape"?"横版 16:9":video.orientation==="portrait"?"竖版 9:16":video.orientation||"方向未记录")} · {task.polished_drafts?.find(d=>d.id===video.draft_id)?.prompt_name||video.draft_id||"分享稿"}{video.voice?` · ${video.voice}`:""}</b>
        <code>{video.absolute_path||"文件缺失或路径无效"}</code>
        <button type="button" className="secondary" disabled={!video.absolute_path} onClick={()=>video.absolute_path&&copy(video.absolute_path)}>复制 JSON</button>
      </article>):<p>视频尚未生成</p>}</div>
      {message&&<p role="status">{message}</p>}
      {manual&&<label>手动复制 JSON<textarea aria-label="手动复制 JSON" readOnly value={manual} onFocus={e=>e.currentTarget.select()}/></label>}
    </section>
  </div>;
}

