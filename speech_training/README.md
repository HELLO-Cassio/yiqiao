# 中文构音障碍语音微调与对照评测

本目录将工作包中的 Whisper/TORGO 英文评测思路改为可复现的中文流程。现已导入 CSD 的 8 段真实中文预览录音，完成一次**数数任务弱标注微调实验**；它没有逐句核验转写或说话人对应表，**不能作为日常中文构音识别准确率、方言适应或未见说话人泛化结论**。不能把仅设置 `language=zh`、调整热词或对普通语音加扰动称为完成微调。

推理使用多语言 Whisper 底座；只有真实训练完成、导出成功的模型才能作为适配模型交给语音服务。普通录音、模拟含糊发音和本目录单元测试用的合成 WAV 不能代替真实构音障碍数据。

## 依赖与设备

清单校验和 CER 计算只用 Python 标准库。训练、模型导出与实际 ASR 比较使用独立的 Python 3.10+ 环境，安装 [requirements.txt](./requirements.txt)。GPU 训练另需与显卡匹配的 PyTorch/CUDA 安装；显存、训练时间和效果需要实测，不作保证。

```powershell
python -m venv .venv-speech-training
.venv-speech-training/Scripts/python -m pip install -r speech_training/requirements.txt
```

下文的 `python` 指安装了这些依赖的解释器；命令在项目根目录运行。`validate` 不下载任何数据或模型。`train` 显式执行后才会读取指定 HF 模型或从 Hugging Face 下载训练用权重。应用里的 `models/speech/whisper-small` 是 CTranslate2 推理模型，不能直接作为 HF 训练输入。

## 准备真实中文录音清单

[manifest.example.jsonl](./manifest.example.jsonl) 仅定义格式，其中三个 WAV **不存在**，不能用于训练或报告效果。请复制并替换为真实已授权的录音与标注；相对路径以清单所在目录为基准。

每行一个 JSON 对象，必填字段如下：

| 字段 | 说明 |
| --- | --- |
| `audio` | 已分句的单/双声道、未压缩 PCM WAV；0.3–30 秒。按实际采样率读取并在模型侧重采样为 16kHz |
| `text` | 已确认的实际表达内容；1–300 个字符，不把用户没说完的后半句写进 ASR 标注 |
| `speaker_id` | 说话人匿名编号 |
| `session_id` | 此人的录音时段/日期编号；一个时段全部放进同一分区 |
| `recording_id` | 此人原始录音的编号；切片/变速/加噪等衍生录音复用同一编号 |
| `split` | `train`、`validation`、`test`，三种分区均必须存在 |
| `language` | `zh` 或 `zh-CN`；本流程不接受英文标注清单 |
| `is_dysarthric` | 真实构音障碍语料为 `true`，普通对照录音为 `false`；不根据识别错误率推断诊断 |

```powershell
python -m speech_training validate --manifest speech_training/data/zh.jsonl
```

默认 `--split-policy personalized` 允许同一个人在不同录音时段进入不同分区，适合个人适配，但不能据此声称对未见使用者有效。评估新使用者时，请加 `--split-policy speaker-independent`，训练、验证、测试说话人必须完全分离。

校验拒绝跨分区的同人同录音时段、同原始录音编号和字节完全相同的音频。变换过的音频需要正确保留 `recording_id`，不能仅靠文件名或哈希避免数据泄漏。清单校验同时报告跨分区重复参考文本数量；如需证明对新句子的泛化，另外保留未见句子和联系人/物品名称。训练、验证和测试录音必须在调参前划分。

## 真正训练中文权重

```powershell
python -m speech_training train --manifest speech_training/data/zh.jsonl --base-model openai/whisper-small --output models/speech/zh-hf --device cuda
```

默认对解码器交叉注意力的 Q/V 投影进行小规模真实权重更新，冻结其余权重；这不是 LoRA，也不是文字纠错。可选择 `--tune decoder` 训练整个解码器，但资源需求更大。默认批大小为一，通过 `--accumulation-steps 4` 累积梯度，按验证集 CER 保存最优轮次。测试集完全不参与训练与选模型。

若要在工作包引用的英文 TORGO 微调模型上继续训练，可将 `--base-model` 指向它的 Hugging Face ID 或本地 HF 目录，例如 `kesbeast23/torgo-dysarthric-whisper-small`。该模型必须保留多语言词表及 `<|zh|>` 标记；纯英文 `small.en` 等检查点会被拒绝。英文构音障碍训练并不能保证对中文有收益，是否优于从原始多语言底座训练，需要分别测量。

输出为完整 HF 检查点与 `training_run.json`，记录来源底座、数据指纹、训练范围、随机种子、实际优化步数、验证 CER 和最优轮次。`selected_best_optimizer_steps` 记录实际保存权重对应的优化步数；混合精度跳过全部更新的轮次不能入选。只有实际完成优化与验证后，状态才写为 `complete`；中断/空数据/缺失依赖不会产生可宣称完成的训练结果。

## 导出到意桥语音服务

```powershell
python -m speech_training export --checkpoint models/speech/zh-hf --output models/speech/zh-ct2
```

导出 CTranslate2 模型、离线 `tokenizer.json`、特征配置和 `yiqiao_model.json`。默认使用 int8，元数据包含 `language: zh`、`adapted: true`、训练来源与分区指纹。没有本流程的完整训练记录时拒绝导出，避免把通用或英文模型改个名称就称为中文构音增强。

导出目录由主项目的语音服务配置为适配模型目录，具体环境变量和启动方法见 [项目说明](../README.md)。导出成功说明权重已训练并可部署，**不代表性能已经提高**，应先完成下列对照实验。

## 同一录音上的中文 CER 对比

```powershell
python -m speech_training evaluate --manifest speech_training/data/zh.jsonl --baseline models/speech/whisper-small --adapted models/speech/zh-ct2 --output speech_training/reports/comparison.json
```

两种模型逐一处理同一批保留测试 WAV，均固定 `language=zh`、`task=transcribe`、beam=5、temperature=0，关闭 VAD、热词和上下文提示，以避免把分段或纠错收益混入模型收益。评测会检查测试音频哈希是否出现在适配模型的训练/验证记录中。

报告保留逐句参考、两份原始转写、替换/删除/插入计数、总体 CER、每位说话人 CER、说话人宏平均 CER 和实测推理时间。CER 为 `(S+D+I)/N`，可能大于 1；不换算成伪造的识别置信度。统一归一化为 NFKC、小写，去空白与标点，保留 `-+%` 符号；否定词不会删除。报告不包含 LLM 修正，半句的完整意图应在 Agent 任务评估中另算。

这是探索性对照，报告没有自动证明统计显著或对所有构音障碍使用者有效；应结合说话人数、可懂度、方言和独立录音时段解释结果。真实标注音频没有准备好之前，本项目没有正式适配前后准确率数据；弱标注实验只提供任务文本差异与逐段原始输出。

## CSD-615 中文预览实验

2026-12-04 使用用户提供的本地预览数据完成真实权重更新，而非仅修改提示词。源目录只有 8 段 MP3，总时长约 59.989 秒；没有视频。源 CSV 是 615 条严重度记录（`median` 为三位评分者的中位数），不是 615 对音频/转写。来源说明见 [CSD-615](https://github.com/aiot-ssmc/CSD-615)。

### Hospital A–H 对应范围

可以将 CSV 按 `site` 分为 8 个同名展示组，但没有 `sample_id → 音频/视频文件` 连接键，不能声称 8 段预览分别来自这 8 家医院。医院匿名编码也不是视频流地址。导入报告保留每组 `video_uri: null`、`matched_audio: []`，不编造来源。

| CSV 站点 | 样本 | 正常 / 轻 / 中 / 重 |
| --- | ---: | --- |
| Hospital A | 186 | 152 / 12 / 11 / 11 |
| Hospital B | 111 | 79 / 4 / 8 / 20 |
| Hospital C | 89 | 77 / 7 / 4 / 1 |
| Hospital D | 69 | 33 / 4 / 8 / 24 |
| Hospital E | 55 | 38 / 5 / 5 / 7 |
| Hospital F | 52 | 41 / 8 / 2 / 1 |
| Hospital G | 16 | 12 / 1 / 1 / 2 |
| Hospital H | 16 | 10 / 1 / 1 / 4 |
| Hospital I | 12 | 8 / 0 / 0 / 4 |
| Hospital J | 9 | 8 / 1 / 0 / 0 |

A–H 合计 594 条，I/J 的 21 条仍保留在审计中；没有静默丢弃。CSV 原始分区为 train 422、val 97、test 96。由于预览没有对应的样本编号，**不能给 8 段预览套用这些原始分区**。

### 本次训练与结果

- 底座：多语言 `openai/whisper-small`，来源修订 `973afd24965f72e36ca33b3055d56a652f456b4d`，不是纯英文 `.en` 检查点。
- 目标文本：资料给定任务“从一数到十”，**未核验实际说出的字**，全部标记 `task_prompt_unverified`。这不是半句补全或方言训练语料。
- 固定录音分区：四种程度的 `_01` 为训练，正常/轻度 `_02` 为验证，中度/重度 `_02` 为测试。4/2/2 分区不声称说话人独立；未知说话人、时段和医院均为 `null`，不是虚构编号。
- CPU 训练；解码器交叉注意力 Q/V 共 14,174,208 个参数可训练；学习率 5e-5、累积 4、种子 42、最多 8 轮、耐心 3。实际执行 4 轮/4 次优化更新，验证任务文本 CER 始终为 0.05，选中第 1 轮、对应 1 次更新的检查点。48 个目标权重张量改变，其他权重未变。
- 以同源 HF 未训练权重、同版 CTranslate2 和相同 int8 设置另导出未微调控制模型，再与实验模型比较，减少既有应用模型转换差异的干扰。同一批两段保留测试 WAV、相同无提示解码设置：中度样本从长串重复变为 `1,2,3,4,5,6,7,8,9,10`；重度样本两模型均为“第 2 3 4 5 6 7 8 9”，没有改善。
- 对未经核验的任务文本，同源对照的原始字符差异率 5.85 → 1.05；将两方阿拉伯数字统一为中文数词后为 5.45 → 0.10。**这不是识别准确率。** CER 可超过 1，大量重复会产生插入错误；数字格式不同也会影响原始 CER。另保留当前应用基线的对照（5.70 → 1.05，格式统一后 5.30 → 0.10），不与同源控制混淆。
- 必须同时看负对照：完全不读取音频、恒定输出“一二三四五六七八九十”，在本次同文本弱标签上就有零错误。因此，上述差异下降不能证明真实声学识别或日常指令泛化改善。

实验输出位于 [可试听实验报告](../speech_runs/csd-615-preview/report.html)、[导出模型](../models/speech/csd-preview-counting-ct2/)、[HF 检查点](../models/speech/csd-preview-counting-hf/)、[同源配对对照](../speech_runs/csd-615-preview/comparison.json)、[当前应用基线对照](../speech_runs/csd-615-preview/comparison-application-baseline.json)、[权重核验与依赖版本](../speech_runs/csd-615-preview/weight_verification.json)。这些本地产物及原始数据均不纳入 Git。

实验元数据为 `deployment_ready: false`。即使把实验目录填到适配模型环境变量，语音服务也不会把它暴露为正式构音模式；现有默认模型与环境配置未改。要继续正式训练，需要核验 [逐句标注模板](../speech_data/csd-615-preview/annotations.csv)，并补齐样本与媒体、说话人和录音时段关系。ASR 比较和说话人身份识别是两种任务；当前不能计算身份识别准确率。

### 复现命令

以下准备输出目录必须不存在或为空，以保护人工标注。训练用独立 Python 3.12 环境及上述依赖；不修改推理环境。

```powershell
.venv-speech-training/Scripts/python.exe -m speech_training prepare-csd --source "构音识别工作包/data/raw/csd-615-preview" --output speech_data/csd-615-preview --weak-counting
.venv-speech-training/Scripts/python.exe -m speech_training validate --manifest speech_data/csd-615-preview/weak-counting.jsonl --split-policy recording-only
.venv-speech-training/Scripts/python.exe -m speech_training train --manifest speech_data/csd-615-preview/weak-counting.jsonl --split-policy recording-only --allow-weak-labels --base-model models/speech/whisper-small-hf --output models/speech/csd-preview-counting-hf --device cpu --epochs 8 --patience 3
.venv-speech-training/Scripts/python.exe -m speech_training export --checkpoint models/speech/csd-preview-counting-hf --output models/speech/csd-preview-counting-ct2
.venv-speech-training/Scripts/ct2-transformers-converter.exe --model models/speech/whisper-small-hf --output_dir models/speech/csd-preview-baseline-ct2 --quantization int8 --copy_files preprocessor_config.json tokenizer.json
.venv-speech-training/Scripts/python.exe -m speech_training evaluate --manifest speech_data/csd-615-preview/weak-counting.jsonl --split-policy recording-only --baseline models/speech/csd-preview-baseline-ct2 --adapted models/speech/csd-preview-counting-ct2 --output speech_runs/csd-615-preview/comparison.json
```

`recording-only` 只放宽明确未知的说话人/时段字段，不放宽同录音编号或相同音频的跨分区检查。弱标签训练必须显式添加 `--allow-weak-labels`，不能静默作为人工金标准。评测按已解码的相同音频数组调用两种模型，避免较新 PyAV 与 faster-whisper 文件路径解码参数不兼容；不裁掉停顿或重度发音。

## 验证与上游依据

```powershell
python -m unittest discover -s tests -p "test_speech_training.py"
```

这些测试验证数据隔离、中文字符错误计算、英文词表拒绝和固定音频评测编排，不运行真实训练，不代表识别精度。

- [Transformers Whisper 文档](https://huggingface.co/docs/transformers/model_doc/whisper)
- [CTranslate2 Transformers 转换文档](https://opennmt.net/CTranslate2/guides/transformers.html)
- [faster-whisper 模型推理与转换](https://github.com/SYSTRAN/faster-whisper)
