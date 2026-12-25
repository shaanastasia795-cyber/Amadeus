# 本地语音识别模型

本版使用 sherpa-onnx 在本机运行以下预训练模型。两遍识别只处理内存里的麦克风音频，不会保存录音。

- [X-ASR](https://github.com/Gilgamesh-J/X-ASR) 由 Gilgamesh-J 等作者提供，用于流式中英转写。[模型说明](https://huggingface.co/GilgameshWind/X-ASR-zh-en) · [Apache License 2.0](X-ASR.txt)
- [SenseVoiceSmall](https://huggingface.co/FunAudioLLM/SenseVoiceSmall) by FunAudioLLM / FunASR, Alibaba Group. 用于中文整句复核。[FunASR Model License v1.1](SenseVoiceSmall.md)
- [Silero VAD](https://github.com/snakers4/silero-vad) 检测人声和停顿。

ONNX 版本来自 [k2-fsa/sherpa-onnx 官方模型发布页](https://github.com/k2-fsa/sherpa-onnx/releases/tag/asr-models)。本地未修改权重。

- sherpa-onnx-x-asr-160ms-streaming-zipformer-transducer-zh-en-int8-2026-06-05
- sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17
- silero_vad.onnx
