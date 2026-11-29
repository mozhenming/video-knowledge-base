# LICENSE-NOTICE · 第三方资源许可声明

本项目主代码以 [MIT License](LICENSE) 开源。本仓库（及二进制分发包）包含以下第三方资源，使用时须遵守其各自许可条款。

## 1. 内置模型（随 Setup 安装包 / models 目录分发）

### 1.1 SenseVoice-Small（本地语音转写模型）

| 项 | 内容 |
|---|---|
| 模型来源 | [FunAudioLLM/SenseVoiceSmall](https://huggingface.co/FunAudioLLM/SenseVoiceSmall)（阿里通义语音团队） |
| 文件 | `models/sensevoice/model.onnx`（社区 ONNX 导出）、`tokens.txt` |
| 许可 | **Model License**（HuggingFace 标注 `other/model-license`；ModelScope 镜像标注 Apache-2.0） |
| 义务 | 再分发/商用前请核对[官方许可原文](https://huggingface.co/FunAudioLLM/SenseVoiceSmall)与 [FunAudioLLM 项目](https://github.com/FunAudioLLM/SenseVoice)的最新条款；本项目不对模型许可作任何背书 |

### 1.2 harrier-oss-v1-270m（本地向量/嵌入模型，int8 ONNX 量化版）

| 项 | 内容 |
|---|---|
| 模型来源 | [microsoft/harrier-oss-v1-270m](https://huggingface.co/microsoft/harrier-oss-v1-270m)（Microsoft 多语言文本嵌入模型家族） |
| 文件 | `models/embedding/harrier-oss-v1-270m/`（社区 int8 量化导出） |
| 许可 | **MIT**（HuggingFace 元数据标注） |

## 2. 主要开源依赖（节选，详见 requirements.txt / package.json）

| 依赖 | 许可 |
|---|---|
| Flask、Jinja2、Werkzeug | BSD-3-Clause |
| SQLAlchemy | MIT |
| yt-dlp | Unlicense（公有领域） |
| f2 | Apache-2.0 |
| lightrag-hku | MIT |
| faster-whisper / ctranslate2 | MIT |
| jieba | MIT |
| sqlite-vec | Apache-2.0 |
| DrissionPage | MIT |
| Vue 3 / Element Plus / echarts | MIT |
| PyInstaller | GPL-2.0-with-bootloader-exception（仅构建工具，不随产物分发 GPL 代码） |
| tiktoken | MIT |

## 3. 历史声明（v1.8.2 曾包含，现已移除，仅留档）

v1.8.2 版本曾内置 Live2D 桌宠「DeepSeek 娘」模型（CC BY-NC-SA 4.0，皮套作者 donkyi / 人设 @ZipZipPipe / 原型「溟月」@上善无形）及 Live2D 官方示例模型 Haru。**该组件已在 v1.8.2 回退时彻底移除**（当前代码与分发包均不含任何 Live2D 资源），其非商业（NC）约束不再适用于本项目的后续版本。Live2D Cubism Core 运行时从未随仓库分发（其许可禁止再分发）。

## 4. 商标声明

本项目为独立开源项目，与 Microsoft、阿里/通义、DeepSeek、哔哩哔哩、抖音、YouTube 等公司及其产品无关联、无背书。提及的平台名称仅描述互操作目标。
