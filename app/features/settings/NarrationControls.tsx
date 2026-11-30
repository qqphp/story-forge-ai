import type { VoiceFilters, VoiceItem } from "@/app/features/shared/types";
import { emptyVoiceFilters, filterVoices, languageCode, roleLabel, voiceFilterDefinitions } from "@/app/features/voices/voice-catalog";
import { SpeechRateControl, SpeechStyleControl, VoiceControl } from "./SelectionControls";

export const emptyNarrationFilters = (): VoiceFilters => ({language:"",locale:"",scenario:"",personality:""});

type Props = {
  voices: VoiceItem[]; voiceNames?: string[]; voice: string; rate: number; style: string; role: string;
  filters: VoiceFilters; onFilters: (filters: VoiceFilters) => void;
  onVoice: (voice: string) => void; onRate: (rate: number) => void;
  onStyle: (style: string) => void; onRole: (role: string) => void;
  label?: string; disabled?: boolean;
};

export function NarrationControls({voices,voiceNames=[],voice,rate,style,role,filters,onFilters,onVoice,onRate,onStyle,onRole,label="配音音色",disabled=false}:Props) {
  const state={...emptyVoiceFilters,...filters};
  const definitions=voiceFilterDefinitions(voices,state);
  const languageDefinition=(state.locale?voiceFilterDefinitions(voices,{...state,locale:""}):definitions).find(item=>item.key==="language");
  const filtered=filterVoices(voices,state);
  const active=Object.values(filters).some(Boolean);
  const names=voices.length?filtered.map(item=>item.short_name):active?[]:voiceNames;
  const roles=voices.find(item=>item.short_name===voice)?.roles||[];
  const setFilter=(key:keyof VoiceFilters,value:string)=>{
    const next={...filters,[key]:value};
    if(key==="language"&&value&&next.locale&&languageCode(next.locale)!==value)next.locale="";
    onFilters(next);
  };
  return <div className="narration-controls">
    <div className="narration-filters">
      {([['language','语言'],['locale','地区'],['scenario','场景'],['personality','性格']] as const).map(([key,title])=>{
        const definition=key==="language"?languageDefinition:definitions.find(item=>item.key===key);
        return <label key={key}>{title}<select disabled={disabled||!definition} value={filters[key]} onChange={e=>setFilter(key,e.target.value)}>
          <option value="">全部{title}</option>
          {definition?.options.map(option=><option key={option.value} value={option.value}>{option.label}（{option.count}）</option>)}
        </select></label>;
      })}
      <button type="button" className="secondary compact-button" disabled={disabled||!active} onClick={()=>onFilters(emptyNarrationFilters())}>重置筛选</button>
    </div>
    <div className="workflow-speech-grid">
      <VoiceControl label={label} voices={names} value={voice} disabled={disabled} onChange={next=>{onVoice(next);onStyle("");onRole("");}}/>
      <SpeechRateControl value={rate} onChange={onRate} voice={voice} disabled={disabled}/>
      <SpeechStyleControl voices={voices} voice={voice} value={style} disabled={disabled} onChange={next=>{onStyle(next);if(!next)onRole("");}}/>
      <label className="speech-style-control">角色<select value={role} disabled={disabled||!roles.length||!style} onChange={e=>onRole(e.target.value)}>
        <option value="">不指定角色</option>
        {role&&!roles.includes(role)&&<option value={role}>{roleLabel(role)}（当前音色不支持）</option>}
        {roles.map(item=><option key={item} value={item}>{roleLabel(item)}</option>)}
      </select><small>{!roles.length?"当前音色不支持角色":!style?"请先选择说话风格，再选择角色":"角色将应用于试听和正式合成"}</small></label>
    </div>
    {active&&voices.length>0&&!filtered.some(item=>item.short_name===voice)&&<p className="narration-filter-note" role="status">当前音色不符合筛选条件，已保留选中值。匹配到 {filtered.length} 个音色，请从列表中选择。</p>}
  </div>;
}

export function SpeechParameterNote() {
  return <p className="speech-parameter-note">语言、地区、场景、性格用于筛选音色；音色、说话风格、角色和语速会影响实际合成。部分音色的语速由服务自动控制。</p>;
}
