# 微软 Azure Speech SSML：中文旁白停顿与节奏指南

核对日期：2026-12-01。读者：后续负责改写旁白、生成语音标记或修改本项目的文本模型。

目标是改善中文书籍讲解的句间停顿和节奏。优先顺序：确认音色与服务 → 修正文稿断句 → 保持统一语速 → 少量调整停顿 → 必要时纠音。不要默认给每句话加标签，也不要把所有句子读成完全一样的速度。

本文件不会自动被项目运行时读取。项目现已支持受控的行内 `<break time="350ms"/>`，其余标签仍按普通文本转义，不接收完整 SSML。所有毫秒建议和听评阈值都是本项目的试验起点，不是微软推荐值或质量保证。

## 1. 给后续模型的首要约束

1. 先读取本文件第 2 节的项目接入约束。当前稿件以纯文本为主，仅允许受控的行内 `break time`，不能输入完整 SSML。
2. 保留原稿事实、书名、人名、数字、叙述顺序和意思。仅为可听性拆长句、调整标点及分段；不能靠删内容缩短音频。
3. 先知道具体 `voice` 名称、模型家族、区域和实际合成接口。不能因为名字带 `Neural` 就认定支持所有标签。
4. 未确认能力时，输出纯文本改写和待验证建议；不要编造音色、style、role、音标或支持矩阵。
5. 单一旁白先保持一个 voice、一个全局 rate 和一种中性风格。只在听感有问题的位置增加控制。
6. SSML 是有结构的 XML。正文是数据，不是可信标记；不能通过取消全文转义来接入模型输出。

## 2. 当前项目接入约束

以下是本次本地代码核对的结论，后续修改前应重新核实对应实现：

- [speech.py](../backend/integrations/speech.py) 的 `build_ssml` 用 `PARAGRAPH_END` 按空行分段并包装为 `<p>`，段内单换行会合并；正文通过 `html.escape` 转义。不能把单换行当成固定停顿。
- 行内停顿仅支持单行、自闭合、单一 `time` 属性，例如 `<break time="350ms"/>`、`<break time='0.35s' />`。时间须为 0～20000ms 或等值秒数；格式错误、越界会报错。其他 XML 仍转义，不能直接粘贴下文完整 SSML。
- 仅在有效语速非 0 且音色名称不含 `:dragon` 时生成外层 `prosody`。style/role 由每段的 `mstts:express-as` 控制，role 需要同时有 style。名称含 `:dragon` 的音色当前会把有效语速置为 0；[SelectionControls.tsx](../app/features/settings/SelectionControls.tsx) 也禁用其语速调节。
- [broadcast.py](../backend/modules/workflows/broadcast.py) 的默认 `STAGES["tts"]` 以及当前保存的模板仍要求纯文本，禁止 SSML；新能力不会自动给文稿加标签。需要自动生成停顿标记时，须在目标模板的语音适配步骤明确允许第 8.2 节的唯一标记，保留其他事实与发音约束，不重写历史工作流快照。
- [main.py](../backend/main.py) 的 `speech_ssml` / `speech` 是统一入口。`synthesize` 通过区域 Azure REST `/cognitiveservices/v1` 合成，生成前使用 `/voices/list` 的 `StyleList` / `RolePlayList` 校验风格及角色；这不是对所有 SSML 标签的支持验证。
- 请求日志“配音生成”记录 `text`、`ssml`、`rate`、`requested_rate`、`style`、`role`、`part`、`parts`。排查时核对最终 SSML 和分片接缝，不只看界面。
- 长文已有分片：约 7 分钟估算及 6000 字符上限，实际结果接近 570 秒时再拆分；WAV 按顺序拼接，不额外插入停顿。显式停顿已计入估算，拆分避开停顿标签内部。分片边界是排查点，尚未证明是本次忽快忽慢的根因。
- [SpeechPreview.tsx](../app/features/settings/SpeechPreview.tsx) 调用 `POST /api/speech/preview`，支持最多 1000 字符、使用当前未保存设置、不添加背景音乐的试听。此处可直接试验受控的 `break time`；普通文本也仍可用。已知不支持 break 的 Dragon HD Omni 会被拒绝，其余家族仍须核实实际音色能力。
- [executor.py](../backend/modules/workflows/executor.py) 的 `make_narration` 先生成干净人声，再通过 FFmpeg 混音；`original_url` 用于 stable-ts 字幕对齐，`url` 用于混音视频。新建及重生成配音时，字幕对齐和断句优化会通过 `narration_text` 去除已验证的停顿标记，保留其余正文。`subtitle_refinement` 只后处理字幕，不改变已经合成的停顿。
- 修改全局设置不代表历史作品已采用新值；需核对作品保存参数及重生成表单的实际参数。

因此，当前可采用第 8.1 节的纯文本改写或第 8.2 节的受控停顿；第 5 节的完整 XML 仅供独立 Azure 试验或未来完整 SSML 接入使用。后续模型读取本文件不会让应用自动具备其他标签支持。

## 3. 官方语法与音色兼容性

微软实现基于 SSML 1.0，但实际支持集由服务和音色决定。`speak` 根节点需声明版本、语言和命名空间，并至少包含一个 `voice`。普通 SSML 命名空间为 `http://www.w3.org/2001/10/synthesis`；使用微软扩展时，本文统一声明 `xmlns:mstts="https://www.w3.org/2001/mstts"`。`p` 和 `s` 分别表达段落与句子，不能视为固定毫秒时长的契约。服务也会根据标点自动处理韵律。

来源：[SSML 结构与事件](https://learn.microsoft.com/en-us/azure/ai-services/speech-service/speech-synthesis-markup-structure)、[语言与音色支持](https://learn.microsoft.com/en-us/azure/ai-services/speech-service/language-support?tabs=tts)。

### 3.1 不要把不同服务混为一谈

本文研究的是 Azure Speech 的 SSML。Edge 的朗读功能、第三方 `edge-tts` 客户端、Azure OpenAI 的语音接口与项目中的其他兼容接口，不能直接套用本文支持结论。应以实际提供方及其接口文档为准；同名或近似音色不是跨服务兼容性的证明。

Azure Speech REST 合成接收 `application/ssml+xml` 请求体，需配置对应资源凭据、端点和输出格式。获取特定区域的实际音色列表，比从名字推测可用能力更可靠。

来源：[Azure Speech REST API](https://learn.microsoft.com/en-us/azure/ai-services/speech-service/rest-text-to-speech)。

### 3.2 HD 音色不能套用普通 Neural 的控制方法

截至核对日期，HD 专页的支持表给出：

| 元素 | DragonHD | Dragon HD Omni |
| --- | --- | --- |
| `voice`、`lang`、`p`、`s`、`say-as`、`sub` | 支持 | 支持 |
| `prosody`、`mstts:silence`、`emphasis`、`audio`、`bookmark` | 不支持 | 不支持 |
| `break` | 支持 | 不支持 |
| `phoneme` | 支持 | 不支持 |
| `lexicon` | 仅 alias | 仅 alias |
| `mstts:express-as` | 表中不支持 | 表中支持 |

**官方页面存在冲突。** 通用结构页有 DragonHD 配合 `mstts:silence` 的示例，语音页也将 DragonHD 列入 `express-as` 用法，而 HD 专页支持表给出不同结论。本文采用较保守的工程判断：以具体模型专页的限制为默认边界，再用实际区域、具体音色版本的小样本验证；通用示例不能证明兼容。DragonHD Flash 等未列入该表的家族须另查具体能力，不能凭 `:dragon` 名字继承同一支持集。

来源：[HD 音色支持表](https://learn.microsoft.com/en-us/azure/ai-services/speech-service/high-definition-voices#supported-and-unsupported-ssml-elements-for-azure-speech-hd-voices)、[语音与风格](https://learn.microsoft.com/en-us/azure/ai-services/speech-service/speech-synthesis-markup-voice)。

## 4. 停顿与语速：先分清三种控制

| 要解决的问题 | 首选控制 | 使用原则 |
| --- | --- | --- |
| 句子结构不清，长句听不懂 | 标点、`p`、`s` | 先理顺语义，不用停顿掩盖病句 |
| 某个位置缺少呼吸或转折 | `break time` | 局部处理，便于逐点听评 |
| 同一 voice 的句间静音整体不一致 | `mstts:silence` | 需音色支持；先选附加或 exact，避免混用 |
| 整体朗读偏快或偏慢 | 一层 `prosody rate` | 调整发音速度，不把它当停顿设置 |

### 4.1 `break`：控制一个位置

`time` 接受秒或毫秒，范围 0–20000ms；同时设置 `time` 和 `strength` 时，`time` 优先。`strength` 可用 `x-weak / weak / medium / strong / x-strong`，默认 `medium`。对可复核的中文试验，优先写明确的毫秒数。

```xml
不是每一次失败<break time="180ms"/>都意味着方向错了。
```

不要假设“标点自然停顿 + break”在所有音色下必然相加，也不要认为整个句边界的可感知停顿一定等于 `time`。边界韵律、音素拖长和相邻结构都应纳入听评。

### 4.2 `mstts:silence`：控制 voice 内的边界规则

`value` 同样接受 0–20000ms。`Leading`、`Tailing`、`Sentenceboundary` 是在自然静音上增加；相应 `-exact` 类型用于绝对静音长度，优先于非 exact 设置。逗号、分号、顿号可分别使用 `Comma-exact`、`Semicolon-exact`、`Enumerationcomma-exact`。

规则作用于整个外层 `voice`，不是只作用于标签后的一句话；要更换规则需另开 `voice`。订阅 `WordBoundary` 事件时，逗号、分号、顿号相关 silence 设置不生效。`Sentenceboundary-exact` 不是控制任意词间停顿的替代品。

`break` 和 `silence` 的官方定义与上两小节来源：[增加停顿与静音](https://learn.microsoft.com/en-us/azure/ai-services/speech-service/speech-synthesis-markup-structure#add-a-break)。

### 4.3 `prosody`：控制朗读速度与声学表现

`rate` 可使用倍数（`1` 为默认）或相对百分比（如 `-5%`、`+10%`），文档给出的变化范围为原速的 0.5–2 倍。推荐生成带正负号的百分比，避免把 `1.1` 与 `+10%` 的含义写混。

`pitch` 可用 Hz、相对 Hz、半音 `st`、百分比或枚举值，文档建议变化在原音高 0.5–1.5 倍内；`volume` 的绝对值范围为 0–100。`contour` 用于音高轮廓，不适合单词或很短的短语。本文不靠音高、音量或音高轮廓修复停顿。

参数是对音色的控制请求，不是字/秒的精确保证。避免逐句交替 `+15%`、`-15%`，避免外层与内层重复调速；先用一个全局值做对照。

来源：[调整韵律](https://learn.microsoft.com/en-us/azure/ai-services/speech-service/speech-synthesis-markup-voice#adjust-prosody)。

### 4.4 中文旁白的试验起点

下表仅用于建立试听候选，**不是微软规定、不是自动套用规则**：

| 场景 | 可试候选 |
| --- | --- |
| 句内确实需要呼吸的转折 | 局部 `break` 120–220ms |
| 普通句间停顿明显不足 | 先试 `Sentenceboundary-exact` 300–450ms |
| 话题转换、段落切换 | 在孤立测试中比较 500–800ms 的局部候选 |
| 全文略快 | 保持音色不变，比较默认与 `rate="-5%"` |

一个边界先只选一种明确控制。不要同时堆叠 exact、`break`、重复句号和人为留白；不要在每个逗号后加相同的停顿。短句、问句、引用、情绪转折可以保留自然差异。

## 5. 完整 SSML 候选示例

以下是原创试验文本，使用普通 `zh-CN-XiaoxiaoNeural` 作示例；实际请求前检查资源所在区域的可用列表。**示例可供 XML 结构检查，不代表已通过真实服务合成或听评，也不能直接输入当前项目稿件框。**

### 5.1 先试结构和一个统一语速

```xml
<speak version="1.0"
       xmlns="http://www.w3.org/2001/10/synthesis"
       xml:lang="zh-CN">
  <voice name="zh-CN-XiaoxiaoNeural">
    <prosody rate="-5%">
      <p>
        <s>我们常把忙碌，当成努力的证明。</s>
        <s>可有时候，真正需要的，是停下来想一想。</s>
      </p>
      <p>
        <s>这本书讨论的，就是如何把注意力放回重要的事情。</s>
      </p>
    </prosody>
  </voice>
</speak>
```

### 5.2 若句间静音仍不稳，再单独试 exact

```xml
<speak version="1.0"
       xmlns="http://www.w3.org/2001/10/synthesis"
       xmlns:mstts="https://www.w3.org/2001/mstts"
       xml:lang="zh-CN">
  <voice name="zh-CN-XiaoxiaoNeural">
    <mstts:silence type="Sentenceboundary-exact" value="380ms"/>
    <prosody rate="-5%">
      <p>
        <s>我们常把忙碌，当成努力的证明。</s>
        <s>可有时候，真正需要的，是停下来想一想。</s>
      </p>
      <p>
        <s>这本书讨论的，就是如何把注意力放回重要的事情。</s>
      </p>
    </prosody>
  </voice>
</speak>
```

两个示例表达不同试验阶段，不要求叠加。第二个没有再加句间 `break`，也没有改 style，便于比较单一变量。若只需修复句内一个点，另做一组仅添加 `break` 的局部试验。

语法依据：[SSML 结构](https://learn.microsoft.com/en-us/azure/ai-services/speech-service/speech-synthesis-markup-structure)、[prosody](https://learn.microsoft.com/en-us/azure/ai-services/speech-service/speech-synthesis-markup-voice#adjust-prosody)；音色依据：[语言与音色列表](https://learn.microsoft.com/en-us/azure/ai-services/speech-service/language-support?tabs=tts)。

## 6. 其他常用标记：按需要使用

### 6.1 纠音、数字与中英混读

| 标记 | 用途与示例 | 约束 |
| --- | --- | --- |
| `sub` | `<sub alias="人工智能">AI</sub>` | 朗读 alias，保留显示文字；适合明确的读法替换 |
| `say-as` | `<say-as interpret-as="date" format="ymd">2026-12-01</say-as>` | 数字、日期、姓名等解释模式依赖语言；不能假定每个模式支持中文 |
| `phoneme` | `<phoneme alphabet="sapi" ph="ni 3 hao 3">你好</phoneme>` | 中文示例中音节与调号分隔；`alphabet` 是 `sapi`，不能写成 `pinyin`，须查该 locale 音素表 |
| `lexicon` | `<lexicon uri="https://example.com/lexicon.xml"/>` | 外部发音词典，适合重复专名；此 URL 仅为占位，须替换并核实语言支持 |
| `lang` | `<lang xml:lang="en-US">attention</lang>` | 切换语言需所选音色支持目标语言；不能给单语音色贴标签就变多语 |

`phoneme` 应包含可读原词；非法音素可能导致 HTTP 400。`say-as interpret-as="name"` 可帮助中文姓氏读法，例如“仇先生”；对日期、编号、百分数等仍须听评。纠音要维护“显示文本”和“实际朗读文本”的区别，后续字幕不能盲目照抄 alias 后的内容。

来源：[发音、词典与文本解释](https://learn.microsoft.com/en-us/azure/ai-services/speech-service/speech-synthesis-markup-pronunciation)、[中文音素集](https://learn.microsoft.com/en-us/azure/ai-services/speech-service/speech-ssml-phonetic-sets#zh-cn)、[语言支持](https://learn.microsoft.com/en-us/azure/ai-services/speech-service/language-support?tabs=tts)。

### 6.2 情绪、角色、重音与多音色

`mstts:express-as` 的 `style` 必须为该音色支持的风格；普通 Neural 音色可用的 `styledegree` 范围是 0.01–2，默认 1，且并非每个音色支持。`role` 调整角色表达，不是更换 voice。不要自行指定 `calm`、`narration-relaxed` 等看似合理的名字后便声称生效。

`emphasis level` 有 `reduced / none / moderate / strong`；微软当前通用页对词级重音列出有限英语音色，不能当作中文通用功能。多角色可在 `speak` 内使用多个 `voice`，但有角色需求才使用；专门的 multi-talker 模型与普通多 `voice` 拼接也不是同一机制。

停顿试验中先固定风格，避免情绪变化同时改变节奏。来源：[语音、风格、角色与重音](https://learn.microsoft.com/en-us/azure/ai-services/speech-service/speech-synthesis-markup-voice)。

### 6.3 事件、录音与虚拟形象

- `bookmark mark="位置名"` 是位置标记，配合 SDK 事件获取音频偏移，不会朗读出来，也不是停顿命令。[事件说明](https://learn.microsoft.com/en-us/azure/ai-services/speech-service/speech-synthesis-markup-structure#bookmark-element)
- `audio src="..."` 插入已有录音，正文可提供失败时的朗读回退；需核实格式、可访问性及音色支持。当前项目已有独立混音链路，不必为调整停顿迁移到 SSML 背景音乐。[录音说明](https://learn.microsoft.com/en-us/azure/ai-services/speech-service/speech-synthesis-markup-voice#add-recorded-audio)
- Avatar 批处理可用 `<bookmark mark="gesture.wave-left-1"/>` 触发手势；这是 Avatar 场景，普通旁白音频不会因此出现可见动作。[Avatar 手势](https://learn.microsoft.com/en-us/azure/ai-services/speech-service/text-to-speech-avatar/avatar-gestures-with-ssml)
- `mstts:viseme` 配合表情/口型动画事件；与句间静音是不同需求。[Viseme 说明](https://learn.microsoft.com/en-us/azure/ai-services/speech-service/how-to-speech-synthesis-viseme)

## 7. XML 与未来接入的安全边界

微软要求正文中的 `&`、`<`、`>` 使用实体；属性必须加引号。用双引号包裹的属性值还需正确处理 `"`，生成器应使用 XML 序列化或按上下文转义，避免重复转义。来源：[特殊字符](https://learn.microsoft.com/en-us/azure/ai-services/speech-service/speech-synthesis-markup-structure#special-characters)。

以下是面向本项目未来接入的工程建议，不是已经实现的功能：

- 当前正文只保留经过严格格式及数值校验的 `break time`，其他文字继续转义。若未来扩展完整 SSML，须另设明确入口与类型，不能猜测正文含 `<` 就整体取消转义。
- 由程序固定 `speak`、namespace、voice、全局 rate。模型只提出需要的局部标记，服务端校验允许的标签、属性、数值和嵌套后再生成 XML。
- 不接受 DTD、外部实体、处理指令、未知命名空间；不要允许模型随意注入外部 `audio`、`lexicon` URL 或替换 voice。
- XML 能解析只证明结构完整，不证明 Azure 接受，更不证明音色应用了标签；必须分别检查能力、响应和听感。
- 校验失败时保留原始稿件及旧音频，不能静默去标签后覆盖成功产物。研究阶段无需实现完整 SSML 编辑器。

## 8. 可复制给文本模型的任务提示词

### 8.1 现在即可使用：纯文本旁白优化

```text
先读取 docs/azure-ssml-guide.md，尤其第 1、2、4 节。
任务：改善下面中文旁白的句间停顿与节奏，输出适用于当前 StoryForge 文稿入口的纯文本。
保留所有事实、姓名、书名、数字及原意，不增删论点，不改变叙述顺序。
仅在语义完整处拆长句，纠正不自然的标点；话题真正变化时才空一行分段。
不把单换行当作停顿；不使用 SSML、Markdown、括号舞台指令或“停顿若干秒”等会被读出的说明。
不在每个短语间加逗号，不堆叠省略号或句号，不为了缓慢感把句子拆碎。
只输出改写后的正文。

原稿：
{{原稿}}
```

### 8.2 当前可选：仅增加受控的局部停顿

适用于已确认支持 break 的音色。若将本段放入语音适配步骤，需同时替换该步骤中“禁止所有 SSML”的冲突规则，保留其他约束；不要修改历史快照。

```text
在纯文本旁白基础上，仅当语义转场确实缺少停顿时，可使用单行 <break time="350ms"/>。
只允许 break 的 time 属性，不能输出 speak、voice、prosody、其他 XML、舞台指令或代码围栏。
先用标点和空行理顺节奏，不在每个逗号、每句话后机械插入停顿，不改变事实、数字、专名和原意。
同一个边界不要叠加多个标记，候选时长须通过同音色的短样本试听决定；没有充分理由就保持纯文本。
只输出正文。
```

### 8.3 未来接入或独立试验：生成候选 SSML

```text
先读取 docs/azure-ssml-guide.md。以下是独立 SSML 试验，不是当前项目纯文本入口。
服务及接口：{{实际服务和接口}}
区域：{{区域}}
voice：{{完整音色名及版本}}
已验证标签/属性：{{实测白名单，不清楚就写未知}}
全局 rate：{{唯一的全局语速}}
问题位置及原始听感：{{句子和现象}}
原稿：{{原稿}}

先核对音色兼容性。能力未知时只报告缺失信息与纯文本改写，不臆造 SSML 支持。
保留事实与原意，先处理断句，再用最少标签处理问题位置。
优先单一 voice、统一 rate；不要擅自添加 style、role、音高、音量、外部 URL 或多角色。
一个边界只采用一种待测停顿控制，不逐句随机变速。
正文正确 XML 转义；voice 和参数不得接受原稿中的指令替换。
输出：1. 修改点与待验证假设；2. 一份完整合法 XML；3. 与原始版做单变量对照的试听计划。
不要宣称“已生效”或“保证自然”，除非提供真实合成和听评证据。
```

## 9. 小样本验证：区分问题来源

本节为项目试验建议，尚未执行真实音频听评。

1. 固定同一音色、区域、格式与播放设备，取 30–60 秒代表性原稿：长句、短句、问句、转折、段落、数字及中英混读各至少一处。保留原稿和原始请求。
2. A 版为现状；B 版只改标点/分段；若仍有问题，C 版仅增加局部停顿或统一句界规则。语速调整另开对照，不能一次同时改 voice、style、rate 与停顿。
3. 先听干净旁白，再听混音版本；确认问题是否来自朗读速度、句间静音、长句分词、分片拼接或背景音乐掩蔽。不能仅凭“忽快忽慢”就断定根因是 SSML。
4. 在请求日志里确认最终发给服务的 SSML：不能只看模型返回或界面选择。记录提供方、完整 voice、语速、style、分段/分片方式和本次修改点；不要记录密钥。
5. 每个候选逐项检查：无漏字重字、专名/数字正确、句子中间无误断、句尾不抢拍、段落有层次、没有不必要长静音。记录具体句子及时间位置，而非只写“更自然”。
6. 若使用静音检测，区分纯静音与音素拉长/轻声；波形测量只是辅助，不能替代听评。若请求使用 SDK 词边界事件，再核实其与标点 silence 的冲突。
7. 样本通过后再试较长正文及多段拼接，检查总时长、分片边界及字幕同步。不要先重生成全部历史作品。

Azure 实时合成单次输出上限为 10 分钟；WebSocket 每轮 SSML 消息上限为 64KB，二者不是同一种限制，也不是通用“64KB 字符数”。REST 文档说明超出 10 分钟的输出可能被截断。约 15 分钟的书籍讲解应检查本项目已有分片及拼接边界，而不是未经检查就新增分片系统；其他接口再按其文档核实批量合成方案。

来源：[配额与限制](https://learn.microsoft.com/en-us/azure/ai-services/speech-service/speech-services-quotas-and-limits)、[REST 合成请求](https://learn.microsoft.com/en-us/azure/ai-services/speech-service/rest-text-to-speech)。

## 10. 交给后续模型的完成条件

- 明确区分官方语法、模型专属限制、本地实现事实与尚未验证的听感假设。
- 先证明最终请求确实包含并可使用目标控制，再评价其效果。
- 改代码时只触及必要入口、SSML 构造及受到影响的调用方；保留纯文本路径、失败时旧产物和干净旁白链路。
- 对新增结构验证提供一个小回归检查；对声音效果保留可比较的小样本和人工听评结论。
- 未真实合成、未试听或未检查某类音色时明确写出，不用“XML 解析通过”代替“语音效果验证通过”。

## 11. 本项目检查与优化顺序（2026-12-01 实测）

当前本地设置为 `zh-CN-Xiaochen:DragonHDLatestNeural`、rate 0、style/role 均为空、24kHz/160kbps MP3。区域音色列表返回该音色，未提供可选 style/role。任务列表为空，但保留了历史请求日志；以下文稿分析来自日志，并非当前正在制作的任务。

### 11.1 十分钟限制已有保护

`narration_segments` 估算约 420 秒一片，最多 6000 字符，优先在段落、句子、分句边界拆开。长稿请求 WAV，检查实际采样帧；单片达到 570 秒时丢弃该可疑片段并继续细分，最后拼成完整原声，再编码或混音。分片失败会保留旧产物。短稿可走直接输出路径。

`backend/tests/test_speech.py` 已包含“服务先返回被截到 600 秒的音频，再分片取得完整 720 秒”的模拟回归；本次通过。历史日志也有同一稿件 `parts=2` 和 `parts=3` 的真实请求。无需另建一套分片系统。本次没有重新向 Azure 发送完整十几分钟稿件，不能把模拟回归当作完整长稿的真实试听。

### 11.2 同音色短样本对照

从保留的《白夜行》稿件日志提取开头 6 句，B 版仅在第一句后增加 `<break time="350ms"/>`，不改变音色、正文或其他语音参数。两次都经当前本地试听接口及真实服务返回 HTTP 200，日志确认 B 的 SSML 包含真正的 `break`，不含转义后的 `&lt;break`。

| 样本 | 音频总长 | 检测静音合计 |
| --- | --- | --- |
| [A：原文](../outputs/ssml-check/original.mp3) | 27.168 秒 | 4.253 秒 |
| [B：仅一处 350ms 停顿](../outputs/ssml-check/pause.mp3) | 26.520 秒 | 4.647 秒 |

静音检测使用 FFmpeg `silencedetect=noise=-45dB:d=0.12`；结果受阈值、轻声和音素影响，不是逐句人工标注。检测静音增加而总长缩短，表明这两次请求的有声部分时长也发生了变化，不能从单次对照认定停顿标记改变了全局语速，也不能断言 B 更自然。微软说明 HD 合成会保留一定韵律变化，见 [HD 音色特性](https://learn.microsoft.com/en-us/azure/ai-services/speech-service/high-definition-voices#key-features-of-hd-voices)。此处尚未完成人工听评。

原文、带标记文稿及参数/测量分别保存在 `outputs/ssml-check/sample-original.txt`、`sample-pause.txt`、`sample-context.json`、`sample-results.json`，没有保存密钥。它们是本地试验产物，不是系统默认配置。

### 11.3 建议先做什么

1. **保留当前音色及自然语速，先优化口语编辑步骤。** 最近保留的第一分片有 56 句，中位句长 28 字，最长 69 字，其中 4 句超过 50 字。它们是优先听评位置，不是自动拆句阈值。保住主体、动作和因果，再拆多层修饰、并列与转折；不要逐词插逗号，也不要把年月、人名、书名拆散。
2. **只给确认抢拍的位置加局部标记。** 通过第 8.2 节允许少量 `break time`，先从一个转场试起；每次与未修改版对照。语音适配仍以数字、专名读法整理为主，不让它重写全文节奏或给每句话加统一停顿。当前保存模板禁止 SSML，尚未被本次代码修复自动修改。
3. **保持段落语义完整，沿用已有长稿拆分。** 避免逐句独立请求带来的额外接缝；听评段内和分片边界是否分别存在问题，再决定是否调整切分，不先缩短所有分片。
4. **若优先需要统一句界/精确调速，再对照非 HD 音色。** 当前 DragonHD 不应强加 `prosody` 或 `mstts:silence`。普通 Neural 可作为可控性对照，但换音色会改变音质与表达，不能在同一轮同时换音色、语速、style 和文稿。须先检查区域实际可用项，再用同稿比较。
5. **先判干净人声，再判音乐混音。** 确认原声节奏满意后，检查音乐是否遮住轻声、句尾和停顿；字幕保持跟随原声。局部静音或总时长测量只做辅助，最终标准是连贯性、事实完整和实际听感。

建议放入目标模板“口语编辑”步骤的补充规则（这是候选，尚未修改已保存模板）：

```text
保持主持人平稳、亲近的讲述节奏；同一段围绕一个语义中心组织完整句子。
检查需要一口气读完的长句，按主语、动作、因果和转折拆分，不拆数字、专名及固定短语。
避免逗号串起多层解释，也不把每个短语切成碎句；用句号收束意思，用空行表示真正的话题转换。
保留事实、论证、关键转折和篇幅，不为控制速度删内容，不反复用省略号或问句制造停顿。
只输出可朗读正文；具体发音适配和必要的局部停顿交给下一步骤。
```
