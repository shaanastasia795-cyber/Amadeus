<div align="center">

# Amadeus

**Windows x64 桌面 AI 伴侣 · Live2D · 日语情绪语音 · 本地长期记忆 · 可漫游 3D 实验室**

![Version](https://img.shields.io/badge/version-v1.0.1-1f6feb?style=flat-square)
![Platform](https://img.shields.io/badge/platform-Windows%2010%2F11%20x64-0078d4?style=flat-square)
![Python](https://img.shields.io/badge/Python-3.12-3776ab?style=flat-square)
![Frontend](https://img.shields.io/badge/UI-WebView2%20%C2%B7%20Live2D%20%C2%B7%20Three.js-4b5563?style=flat-square)
![License](https://img.shields.io/badge/code-GPL--3.0--only-2ea44f?style=flat-square)

[下载 Release](https://github.com/shaanastasia795-cyber/Amadeus/releases/tag/v1.0.1) · [核心特性](#核心特性) · [快速上手](#快速上手) · [3D 实验室](#在未来道具研究所中漫游) · [日语语音配置](#启用日语语音合成gpt-sovits) · [从源码开发](BUILD.md) · [隐私与限制](#隐私和已知限制) · [源码许可](LICENSE) · [素材授权](ASSETS.md)

</div>

> [!IMPORTANT]
> **使用前请阅读**：自由对话需要自行配置兼容 OpenAI Chat Completions 协议的模型服务，实时日语语音合成需要另行安装兼容的 GPT-SoVITS v5dev 环境。当前 `1.0.1` 版本在请求遗忘个人信息后仍可能将相关记忆发给模型或残留于本地，建议先使用虚构资料体验，详见[隐私和已知限制](#隐私和已知限制)。

## 项目简介

**Amadeus 1.0.1** 是一款面向 Windows x64 的本地桌面 AI 伴侣程序。客户端采用原生 C# 与系统 WebView2 运行时，通过本地进程管道驱动内置 Python 引擎，开箱双击即用，无需手动安装 Python 或打开浏览器。

你可以用文字或中文语音与具备 Live2D 表情和动作演绎的角色对话，搭配日语多情绪朗读、本地语义向量长期记忆、自主选题主动开场、按需摄像头视觉，以及一个可自由环顾与漫游的 3D 未来道具研究所。

![Amadeus 主界面，午后光照下的 Live2D 角色与日语音色试听](https://github.com/user-attachments/assets/67d190d2-e876-408d-b51b-e939a2632f7c)

## 核心特性

- **Live2D 情感演绎与动态姿势**
  - 内置角色 Live2D 模型（物理配置、5 张纹理、17 个表情、43 个动作），支持扶腰、抱胸、垂手、整理领带、扶额 5 种核心姿势间的 20 段平滑转场。
  - 逐句输出 `EMOTION / ZH / JA` 三段式响应，区分 9 类情绪标签（平静、好奇、开心、害羞、不悦、动怒、关心、低落、惊讶），结合短期心情衰减与长期关系状态（熟悉度、信任、温暖、烦躁）自然演进。
  - 在情绪行补充表情指令，如 `happy | wink` 或 `curious | stars`。文字与朗读都按句播放表情，模型漏写标签时会根据明确语气补充反应。表情指令不进入字幕或朗读。
  - 内置 42 条独立世界书按语境动态检索，支持自定义交流偏好（回复长度、调侃程度、追问频率）及防重复检查。
- **本地中文语音识别 + 日语情绪语音合成**
  - **中文语音输入** 使用本地 `sherpa-onnx` 运行 X-ASR 流式转写、SenseVoiceSmall 整句复核和 Silero VAD 人声检测。识别出文字后才打断上一轮播报，输入音频不写入磁盘。
  - **日语情绪朗读**：基于 RE:BOOT 定制方案，内置 5 份定制 GPT 权重与 10 种情绪独立参考音；支持逐句合成、整段连续播放、口型/表情/字幕同步，在语音合成环境可用时，可重播含日语文本的角色消息。按需启动，空闲约 10 分钟自动释放显存。
- **本地语义长期记忆与主动对话**
  - 内置 `Qwen3-Embedding-0.6B`（Q8_0 量化）与 `llama.cpp` CPU 推理库，在本地 SQLite 中维护 1024 维语义向量，离线即可跨会话语义检索与本地摘要整理；也可按需开启「用对话 API 自动整理」。
  - 支持历史会话查看、语音重播、「继续这段对话」以及可选的「跨天接续话题」。
  - 支持「她来开场」与定时/空闲主动联系（自主选题 / 只用角色设定 / 只跟进记忆三种模式），可配置静默时段、每日次数上限、后台闪烁提醒及本地定时提醒。
- **可漫游的 3D 未来道具研究所（Lab）**
  - 基于 Three.js 与 Blender 5.2.6 LTS 制作，内置午后、夕照、深夜三套 4096 × 4096 烘焙室内光照与天空环境（按本机时间自动切换，也可手动切换）。
  - 支持鼠标直接环顾、WASD 行走、滚轮变焦、快捷机位切换及触屏操控；程序依据当前镜头视角、光照与 24 个场景地标在本地生成简短空间描述，无需上传截图即可让角色自然聊起研究所内的陈设与方位。
- **按需摄像头视觉感知**
  - 摄像头默认关闭；用户明确授权并开启后，仅在每次文字提交或语音成句时截取当前单帧 JPEG（长边 ≤ 960 px）随当轮请求发给支持 `image_url` 的多模态模型。图片不写入本地数据库或相册，切后台或切会话自动关闭。
- **稳定独立的桌面架构**
  - 单文件自解压桌面程序，桌面主程序通过本机进程管道通信，语音合成服务只监听 `127.0.0.1`；内置引擎异常退出时按 1s / 2s / 4s 自动指数退避恢复，保留输入框草稿且不误重发请求；长对话与记忆列表支持分段加载。

## 快速上手

### 1. 运行环境要求

- **操作系统**：Windows 10 / 11（64 位）
- **系统运行库**：.NET Framework 4.8、[Microsoft Edge WebView2 运行时](https://developer.microsoft.com/microsoft-edge/webview2/)
- **磁盘空间**：除安装包外，建议为用户目录预留至少 **3 GB** 空间（外部 GPT-SoVITS 环境另计）

### 2. 下载与校验

1. 前往 [v1.0.1 发布页](https://github.com/shaanastasia795-cyber/Amadeus/releases/tag/v1.0.1)，在 **Assets** 中下载 `Amadeus-v1.0.1-win-x64.exe` 和 `SHA256SUMS.txt`（GitHub 自动生成的 Source code 压缩包仅供开发）。请同时阅读[素材使用说明](ASSETS.md)。
2. 在下载目录打开 PowerShell 校验文件哈希，确认一致后再双击运行：

```powershell
Get-FileHash -Algorithm SHA256 .\Amadeus-v1.0.1-win-x64.exe
Get-Content .\SHA256SUMS.txt
```

3. 首次启动会自动将内置运行文件解压至 `%LOCALAPPDATA%\Amadeus\Runtime`，所需时间取决于磁盘性能。

### 3. 配置对话模型 API

1. 打开界面右上角 **设置 → 对话模型**，填写任意兼容 Chat Completions 的服务商信息：
   - **API 基址**：包含服务商要求的路径前缀（例如 `https://example.com/v1`，本地回环地址允许 HTTP）
   - **模型 ID**：支持中文、日语和系统指令的对话模型；如需使用摄像头看图，需选用支持 `image_url` 内嵌 JPEG 的视觉模型
   - **API 密钥**：粘贴令牌原文，程序会自动添加 `Bearer` 前缀
2. 先点击 **测试连接**（仅查询模型列表，不发送聊天记录或记忆，也不会保存配置），再点击 **保存接口**。部分不提供模型列表的服务也可直接保存后发消息验证。
3. 如不希望密钥落盘，可在启动前设置同名环境变量（设置任一非空变量时整组优先使用环境变量并锁定界面配置）：
   - `AMADEUS_API_BASE`
   - `AMADEUS_MODEL`
   - `AMADEUS_API_KEY`

### 4. 初次体验建议

- 先点角色画面右上角的笑脸，选择 **表情试演**。六句静音对白会依次演示疑惑、惊讶、星星眼、冒汗、脸红和眨眼。试演无需 API，不写入聊天记录。实际聊天中表情随台词变化，效果也取决于模型对指令的遵循程度。

- 点击界面播放按钮，即可试听内置约 3 秒的日语样音并检查口型（无需配置 API 或 GPT-SoVITS）。
- 先发送一条不含个人信息的文字验证对话是否正常；使用语音输入时允许麦克风权限即可；仅在信任服务商且模型支持视觉输入时开启摄像头。

## 在未来道具研究所中漫游

![未来道具研究所的 3D 实验室，红莉栖站在实验台前整理领带](https://github.com/user-attachments/assets/d3860e1a-c98e-4c48-8e52-73ecd18709ae)

| 操作 | 作用 |
| --- | --- |
| 点击右上角「进入 Lab」 | 切入 3D 场景并自动开启鼠标环顾（环境不支持指针锁定时在画面内控制视角） |
| 移动鼠标 / 滚轮 | 自由环顾四周 / 镜头变焦 |
| `W` `A` `S` `D` / 数字 `0` | 前后左右行走 / 复位视角 |
| `Esc` / 单击场景 | 释放鼠标以便输入文字、切换机位或返回通话 / 再次单击继续环顾 |
| 触屏设备 | 使用屏幕摇杆移动、拖动画面转向 |

### Blender 场景与光照编辑

在 Lab 内可手动切换**午后、夕照、深夜**三种光照（默认 7–17 时午后、5–7 时与 17–19 时夕照、其余时段深夜）。

如需编辑房间模型、灯光、材质或相机，可从同一发布页另行下载 `Amadeus-v1.0.1-Blender.zip`。包内含清理版 `Future_Gadget_Lab.blend`（5 个场景、3 套世界环境、41 张内嵌贴图）以及桌面版所用的 8 个运行场景文件。导出与烘焙命令见 [场景与光照说明](Amadeus/World/README.md)。

## 语音与内置资源一览

| 模块 | 1.0.1 桌面包内已包含 | 需自行准备 |
| --- | --- | --- |
| Live2D 与 3D 场景 | 角色模型、物理配置、5 张纹理、17 个表情、43 个动作、Cubism Core、20 段姿势转场、Lab 场景资源 | 运行 EXE 无需单独安装 Live2D SDK |
| 日语语音合成 | 5 份定制 GPT 权重、10 种情绪独立参考录音与文本、情绪配置、1 段内置试听 | 兼容的 GPT-SoVITS v5dev 运行环境与基础模型 |
| 中文识别与本地检索 | X-ASR、SenseVoiceSmall、Silero VAD、Qwen3-Embedding-0.6B（Q8_0）及 llama.cpp CPU 组件 | 语音输入需要麦克风 |
| 自由对话与看图 | 桌面客户端、本地记忆系统与空间感知模块 | 兼容 Chat Completions 的对话/视觉模型 API |

> **情绪权重分配说明**：10 种情绪均配有独立参考录音；其中**生气反驳、嘴硬傲娇、慌张害羞、低落悲伤**各配备一份专用 GPT 权重，**温柔关心、激动哽咽、轻快愉悦、无奈吐槽、认真严肃、平静理性**默认共用基础定制权重，程序会按台词自动触发回退权重。参考录音仅用于推理，界面内置试听为单独一段样音。

## 启用日语语音合成（GPT-SoVITS）

未安装 GPT-SoVITS 时，文字对话、Live2D、本地记忆、语音输入与 Lab 均可正常使用。如需开启实时日语语音朗读：

1. 前往 [GPT-SoVITS 官方项目](https://github.com/RVC-Boss/GPT-SoVITS) 获取包含 **v5dev** 与日语前端的兼容整合环境（不同版本的目录结构与底模可能存在差异）。
2. 将解压后的 `GPT-SoVITS` 目录放在与 `Amadeus-v1.0.1-win-x64.exe` 同级的位置，确保目录层级如下（避免多嵌套一层文件夹）：

```text
Amadeus-v1.0.1-win-x64.exe
GPT-SoVITS/
├─ runtime/python.exe
├─ tools/portable_runtime.py
└─ GPT_SoVITS/pretrained_models/
   ├─ gsv-v5-pretrained/s2Gv5dev.pth
   ├─ gsv-v5-pretrained/vocoder.pth
   ├─ chinese-roberta-wwm-ext-large/
   └─ chinese-hubert-base/
```

3. 如果本机已有兼容整合目录，也可在同一个 PowerShell 窗口中通过 `AMADEUS_GSV_HOME` 指定路径后启动（显式指定后程序只查找该目录）：

```powershell
$env:AMADEUS_GSV_HOME = 'D:\Apps\GPT-SoVITS'
.\Amadeus-v1.0.1-win-x64.exe
```

4. **核验提示**：程序启动语音引擎时会校验 `s2Gv5dev.pth`，期望的 SHA-256 为：
   ```text
   16c11fc588a9229a479316a11fc0f518087e79773f5271666a90b39d50460407
   ```
   若日语合成未能就绪，请检查目录嵌套、底模版本，并查看 `%LOCALAPPDATA%\Amadeus\data\voice-startup.log`。

## 项目架构与从源码开发

源码仓库与大体积二进制资源分离存放。主要目录结构如下：

```text
.
├─ Amadeus/
│  ├─ core/          # 对话模型适配、人设与世界书、情绪状态、长期记忆、向量检索、ASR/TTS、Lab 空间感知、视觉与提醒
│  ├─ desktop/       # C# WebView2 桌面壳、进程管道引擎桥接、自检与单文件 EXE 打包脚本
│  ├─ web/           # 前端通话界面、Live2D 渲染与转场、整段音频播放、摄像头采集、Three.js 3D Lab
│  ├─ World/         # Blender 烘焙/导出脚本与 Three.js 打包配置
│  ├─ scripts/       # 本地模型核验与端到端联测脚本
│  ├─ tests/         # Python (unittest) 与 Node.js 自动化测试套件
│  ├─ run.py         # 本地开发预览入口（默认 127.0.0.1:18790，支持 --lab）
│  └─ server.py      # FastAPI / WebSocket 后端应用
├─ tools/
│  └─ restore_assets.py  # 校验 1.0.1 桌面包并恢复开发资源，不执行 EXE
├─ BUILD.md          # 完整环境配置、资源恢复、测试与重新打包指南
├─ LICENSE           # GNU GPL 第 3 版全文
├─ ASSETS.md         # Live2D、语音与 Blender 素材授权
├─ THIRD_PARTY.md    # 第三方组件与素材授权边界说明
└─ CONTRIBUTING.md   # Fork、PR 与问题反馈规范
```

开发者环境需要 **CPython 3.12 (x64)**、**Node.js 20**、已获准使用的 `Amadeus-v1.0.1-win-x64.exe`（用于 `tools/restore_assets.py` 恢复 158 个运行资源）以及自行从 [Live2D 官网](https://www.live2d.com/zh-CHS/sdk/download/web/) 获取的 `live2dcubismcore.min.js`。完整命令请查阅 [安装与开发指南 (BUILD.md)](BUILD.md)。

## 本地数据与配置位置

桌面版运行数据默认保存在 `%LOCALAPPDATA%\Amadeus\` 下（按 `Win + R` 输入该路径即可打开），更换新版 EXE 不会清除个人数据；网页开发模式的数据独立保存在 `Amadeus/data/` 与 `Amadeus/api.json`。

| 路径 | 用途 |
| --- | --- |
| `data/amadeus.sqlite3` | 对话记录、逐句播放信息、长期记忆、语义向量、摘要、提醒与互动状态 |
| `api.json` | 在界面中保存的对话模型接口配置 |
| `Runtime/` | 首次启动自动展开的内置运行库与资源 |
| `Window/` | WebView2 窗口渲染缓存与显示偏好 |

## 隐私和已知限制

- **本地凭据与存储安全**：通过界面保存的 API 密钥以明文写入 `%LOCALAPPDATA%\Amadeus\api.json`，本地对话与记忆未另行加密保存在 `%LOCALAPPDATA%\Amadeus\data` 目录。请勿公开分享配置文件、数据目录、日志或包含密钥的截图；也可改用环境变量注入接口配置。
- **网络数据流向与计费**：中文语音识别与语义向量检索在本机执行。配置外部对话 API 后，输入文本、近期对话、情绪状态、世界书条目及相关记忆会发送给所选服务商；开启摄像头时，发言瞬间还会附带单帧压缩画面。模型服务商可能留存数据并另行计费。
- **遗忘指令存在已知问题**：例如要求忘记邮箱或修改姓名后，旧信息仍可能被带入当次或后续模型请求，或残留在本地记录中。请勿依赖聊天指令清除敏感信息；删除本地配置或数据也无法撤回服务商已经收到的内容。
- **测试建议**：建议现阶段使用测试或虚构资料进行体验与评估，请勿输入密码、真实联系方式、私密影像或机密文件内容。

## 许可、第三方说明与贡献

- **程序源码**采用 [GNU GPL 第 3 版](LICENSE)（`GPL-3.0-only`）。可以使用、研究、修改、商用和按 GPL 条件再分发。分发程序或修改版时请遵守相应的许可声明和源码提供要求。向官方仓库提交的改动由维护者审批。
- **素材单独授权**。Live2D 角色资源、语音权重、参考音频和 Blender 场景的使用范围见 [ASSETS.md](ASSETS.md)。GPL 许可不自动覆盖这些素材。
- **第三方组件与素材**　涉及角色与原作设定、Live2D SDK 及模型、定制语音与参考录音、Blender 场景贴图、Three.js、WebView2、sherpa-onnx、Qwen3-Embedding 及 llama.cpp 等外部内容，各自适用原权利人许可条款。使用或传播前请务必阅读 [THIRD_PARTY.md](THIRD_PARTY.md)。
- **参与贡献与反馈**：欢迎通过 Issue 反馈问题（请注明 Windows 版本、程序版本与复现步骤，勿粘贴密钥或个人信息）或按 [CONTRIBUTING.md](CONTRIBUTING.md) 提交 Pull Request。
