/* eslint-disable jsx-a11y/media-has-caption -- Editable test content provides the spoken transcript. */
import { useEffect, useRef, useState } from "react";
import type { AppSettings } from "@/app/features/shared/types";
import { API_BASE } from "@/app/lib/api";
import { supportsSpeechRate } from "./SelectionControls";

export function SpeechPreview({settings,text,onText,connected}:{settings:AppSettings;text:string;onText:(text:string)=>void;connected:boolean}) {
  const [audio,setAudio]=useState<{signature:string;url:string}|null>(null);
  const [error,setError]=useState<{signature:string;message:string}|null>(null);
  const [pending,setPending]=useState<{signature:string;controller:AbortController}|null>(null);
  const requestRef=useRef<AbortController|null>(null);
  const audioRef=useRef<HTMLAudioElement|null>(null);
  const voice=settings.voices[0]||"";
  const request={text,voice,speech_rate:supportsSpeechRate(voice)?settings.speech_rate:0,speech_style:settings.speech_style||"",speech_role:settings.speech_role||"",voice_format:settings.voice_format,azure_speech_base:settings.azure_speech_base,azure_speech_key:settings.azure_speech_key};
  const signature=JSON.stringify(request);
  const busy=pending?.signature===signature&&!pending.controller.signal.aborted;
  useEffect(()=>()=>{requestRef.current?.abort();},[signature]);
  useEffect(()=>{const player=audioRef.current;return()=>player?.pause();},[audio,signature]);
  useEffect(()=>()=>{if(audio)URL.revokeObjectURL(audio.url);},[audio]);
  const preview=async()=>{
    requestRef.current?.abort();audioRef.current?.pause();
    const controller=new AbortController();requestRef.current=controller;
    setPending({signature,controller});setError(null);setAudio(null);
    try{
      const response=await fetch(`${API_BASE}/api/speech/preview`,{method:"POST",headers:{"Content-Type":"application/json"},body:signature,signal:controller.signal});
      if(!response.ok){const data=await response.json().catch(()=>null);throw new Error(typeof data?.detail==="string"?data.detail:"试听失败，请检查语音参数后重试");}
      const blob=await response.blob();
      if(controller.signal.aborted)return;
      if(!blob.size)throw new Error("语音服务没有返回可播放的音频");
      setAudio({signature,url:URL.createObjectURL(blob)});
    }catch(reason){if(!controller.signal.aborted)setError({signature,message:reason instanceof Error?reason.message:"试听失败，请重试"});}
    finally{if(!controller.signal.aborted)setPending(null);}
  };
  return <section className="speech-preview">
    <label>测试内容<textarea value={text} maxLength={1000} rows={4} onChange={e=>onText(e.target.value)}/></label>
    <div className="speech-preview-actions"><small>{text.length} / 1000 字符 · 使用当前未保存的设置试听，不添加背景音乐；可用 {'<break time="350ms"/>'} 标记局部停顿（需音色支持）</small><button type="button" className="primary" disabled={!connected||busy||!voice||!text.trim()} onClick={()=>void preview()}>{busy?"正在生成试听…":"试听"}</button></div>
    {error?.signature===signature&&<p className="settings-error" role="alert">{error.message}</p>}
    {audio?.signature===signature&&<audio ref={audioRef} key={audio.url} controls autoPlay src={audio.url} aria-label="语音测试播放器"/>}
  </section>;
}
