# 第三方组件与素材

项目原创程序源码采用 [GPL-3.0-only](LICENSE)。Live2D、语音和场景资源的授权范围见 [素材使用说明](ASSETS.md)。对于独立许可的组件，使用者仍享有其原许可证授予的权利。以下清单说明 1.0.1 的主要依赖和资源边界，不能作为权利人的授权证明。

| 内容 | 随包范围与许可线索 |
| --- | --- |
| 角色与作品设定 | 涉及《命运石之门》、牧濑红莉栖等角色、名称、设定与相关视觉内容。原作权利归相应权利人。本项目未声明获得官方认可。 |
| Live2D | 桌面包使用 Cubism Core for Web、角色模型、纹理、动作和转场。SDK 和具体模型的授权分别适用。Core 的使用及随应用分发受 [Live2D 专有软件许可](https://www.live2d.com/eula/live2d-proprietary-software-license-agreement_en.html) 约束，尤其是第 5 节。开发者请通过 [官方 SDK](https://www.live2d.com/zh-CHS/sdk/download/web/) 获取 Core，保留文件中的权利声明。 |
| 语音与权重 | 10 条参考录音来自《STEINS;GATE RE:BOOT》。参考音、台词、试听与示例音、5 份定制权重分别涉及素材、表演或模型权利。基础模型和合成程序由使用者另行取得，参见 [GPT-SoVITS](https://github.com/RVC-Boss/GPT-SoVITS)。上游代码许可不代表授予配音、角色或训练素材的权利。 |
| Blender 实验室 | 编辑工程、模型、物件、印刷贴图、灯光、烘焙图和天空全景随独立资源包提供。其包含的作品元素、文字和图像分别归相应权利人。Blender 软件本身不随包提供。 |
| Three.js | 使用 Three.js 0.180.0。仓库和运行包保留 [Three.js MIT 许可](Amadeus/web/lab/THREE-LICENSE.txt)。打包工具见 [World/package.json](Amadeus/World/package.json)。 |
| 桌面与 Python | 已打包的 WebView2 SDK 组件在 `WebView2/` 保留 LICENSE 和 NOTICE。Python 授权文件位于 `Amadeus/python/LICENSE.txt`。主要库版本及包信息见 [requirements.lock](Amadeus/requirements.lock) 和内嵌 Python 的包元数据。 |
| 中文语音 | 使用 [sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx)、[X-ASR 和 SenseVoiceSmall](Amadeus/desktop/asr-licenses/NOTICE.md) 以及 [Silero VAD](https://github.com/snakers4/silero-vad)。下载位置及校验见 [setup_asr.py](Amadeus/scripts/setup_asr.py)。 |
| 本地检索 | 使用 [Qwen3-Embedding-0.6B-GGUF](https://huggingface.co/Qwen/Qwen3-Embedding-0.6B-GGUF)、[llama.cpp](https://github.com/ggml-org/llama.cpp) 与 LLVM OpenMP。模型说明及三份许可随桌面包保存在 `Amadeus/models/embedding/`。 |

如果要使用或传播某个素材，请先核对该素材的授权范围。非商业用途不会自动取得第三方授权。若发现权利归属或声明有误，请通过仓库联系维护者，并避免公开个人信息。
