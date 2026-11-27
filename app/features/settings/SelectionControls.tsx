import type { VoiceItem } from "@/app/features/shared/types";
import { styleLabel } from "@/app/features/voices/voice-catalog";

import { useId, useState } from "react";

export function SearchableVoiceSelect({voices,value,onChange,disabled=false}:{voices:string[];value:string;onChange:(voice:string)=>void;disabled?:boolean}) {
  const [query,setQuery]=useState(""); const [open,setOpen]=useState(false);
  const filtered=voices.filter(voice=>voice.toLowerCase().includes(query.trim().toLowerCase())).slice(0,40);
  return <div className="voice-select"><button type="button" className="voice-trigger" aria-haspopup="listbox" aria-expanded={open&&!disabled} disabled={disabled} onClick={()=>setOpen(!open)}><span><small>当前音色</small><b>{value||"请选择默认音色"}</b></span><i>{open&&!disabled?"▴":"▾"}</i></button>{open&&!disabled&&<div className="voice-dropdown"><label className="voice-search"><span>⌕</span><input role="combobox" aria-expanded="true" aria-controls="voice-options" value={query} onChange={e=>setQuery(e.target.value)} placeholder="输入名称模糊搜索，如 Xiaoxiao"/></label><div id="voice-options" role="listbox" className="voice-options">{filtered.map(voice=><button type="button" role="option" aria-selected={voice===value} className={voice===value?"selected":""} key={voice} onClick={()=>{onChange(voice);setOpen(false);setQuery("")}}><span>{voice===value?"✓":"声"}</span><b>{voice}</b></button>)}{!filtered.length&&<p>没有匹配的音色</p>}</div><small className="voice-result">显示 {filtered.length} / {voices.length} 个音色</small></div>}</div>;
}

export function VoiceControl({label,voices,value,onChange,disabled=false}:{label:string;voices:string[];value:string;onChange:(voice:string)=>void;disabled?:boolean}) {
  return <div className="voice-control"><span>{label}</span><SearchableVoiceSelect voices={voices} value={value} onChange={onChange} disabled={disabled}/></div>;
}

export function ModelSelect({models,value,onChange,label="模型",disabled=false}:{models:string[];value:string;onChange:(model:string)=>void;label?:string;disabled?:boolean}) {
  const [query,setQuery]=useState(""); const [open,setOpen]=useState(false); const optionsId=useId();
  const choices=models.filter(model=>model.toLowerCase().includes(query.trim().toLowerCase()));
  return <div className="model-select"><button type="button" className="model-trigger" aria-label={`${label}：${value||"未选择"}`} aria-haspopup="listbox" aria-expanded={open&&!disabled} disabled={disabled} onClick={()=>setOpen(!open)}><b>{value||`请选择${label}`}</b><i>{open&&!disabled?"▴":"▾"}</i></button>{open&&!disabled&&<div className="model-dropdown"><div className="model-search"><span>⌕</span><input role="combobox" aria-expanded="true" aria-controls={optionsId} value={query} onChange={e=>setQuery(e.target.value)} placeholder="搜索模型名称"/></div><div id={optionsId} role="listbox" aria-label={label} className="model-options">{choices.map(model=><button type="button" role="option" aria-selected={model===value} className={model===value?"selected":""} key={model} onClick={()=>{onChange(model);setOpen(false);setQuery("")}}><span>{model===value?"✓":""}</span><b>{model}</b></button>)}{!choices.length&&<p>没有匹配的模型</p>}</div><small className="model-result">显示 {choices.length} / {models.length} 个模型</small></div>}</div>;
}

export function FormatSelect({formats,value,onChange}:{formats:string[];value:string;onChange:(format:string)=>void}) {
  const [query,setQuery]=useState(""); const [open,setOpen]=useState(false);
  const choices=formats.filter(format=>format.toLowerCase().includes(query.trim().toLowerCase()));
  return <div className="model-select format-select"><button type="button" className="model-trigger" aria-haspopup="listbox" aria-expanded={open} onClick={()=>setOpen(!open)}><b>{value}</b><i>{open?"▴":"▾"}</i></button>{open&&<div className="model-dropdown"><div className="model-search"><span>⌕</span><input role="combobox" aria-expanded="true" aria-controls="format-options" value={query} onChange={e=>setQuery(e.target.value)} placeholder="搜索音频格式"/></div><div id="format-options" role="listbox" className="model-options">{choices.map(format=><button type="button" role="option" aria-selected={format===value} className={format===value?"selected":""} key={format} onClick={()=>{onChange(format);setOpen(false);setQuery("")}}><span>{format===value?"✓":""}</span><b>{format}</b></button>)}{!choices.length&&<p>没有匹配的音频格式</p>}</div><small className="model-result">显示 {choices.length} / {formats.length} 个格式</small></div>}</div>;
}

export function supportsSpeechRate(voice: string) { return !voice.toLowerCase().includes(":dragon"); }

export function SpeechStyleControl({voices,voice,value,onChange,disabled=false}:{voices:VoiceItem[];voice:string;value:string;onChange:(style:string)=>void;disabled?:boolean}) {
  const styles=voices.find(item=>item.short_name===voice)?.styles||[];
  return <label className="speech-style-control">说话风格<select value={styles.includes(value)?value:""} disabled={disabled||!styles.length} onChange={e=>onChange(e.target.value)}><option value="">自动（由音色判断）</option>{styles.map(style=><option key={style} value={style}>{styleLabel(style)}</option>)}</select><small>{styles.length?"可选；自动风格保留音色的自然表达":"当前音色未提供可选风格，使用自动表达"}</small></label>;
}

export function SpeechRateControl({value,onChange,voice="",disabled=false}:{value:number;onChange:(rate:number)=>void;voice?:string;disabled?:boolean}) {
  if(!supportsSpeechRate(voice))return <div className="rate-control"><span>语速 <b>音色自动控制</b></span><small>当前 HD 音色使用自然语速</small></div>;
  const label=value===0?"正常":`${value>0?"+":""}${value}%`;
  return <label className="rate-control"><span>语速 <b>{label}</b></span><input disabled={disabled} type="range" min="-50" max="100" step="5" value={value} onChange={e=>onChange(Number(e.target.value))}/><small aria-hidden="true" style={{display:"block",position:"relative",height:14}}><span style={{position:"absolute",left:0,whiteSpace:"nowrap"}}>慢 -50%</span><span style={{position:"absolute",left:"33.333%",transform:"translateX(-50%)",whiteSpace:"nowrap"}}>正常</span><span style={{position:"absolute",right:0,whiteSpace:"nowrap"}}>快 +100%</span></small></label>;
}
