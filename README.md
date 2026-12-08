# 意桥

统一交互入口：摄像头、语音、触摸和键盘共同补充同一份需求；不明确时逐轮确认，确认后再执行。

## 启动
安装 Python 3.10 或更新版本，然后双击根目录的 **启动意桥.cmd**。
也可以在本目录执行 `python start.py`。浏览器会自动打开，端口自动选择。
只启动服务：`python start.py --no-browser --port 0`。

基础服务使用 Python 标准库，无需安装后端依赖。浏览器中的语音转写和眼部组件仍受浏览器、设备和联网情况影响。

## 代码在哪里
- `frontend/index.html`：意桥唯一主界面。
- `frontend/styles.css`：圆形摄像头、选项面板、手机/电脑布局。
- `frontend/app.js`：统一输入、会话状态、确认与执行。
- `frontend/core.mjs`：本地需求树、任务校验和眼部辅助计算。
- `frontend/sensors.js`：眼部与约定动作检测组件。
- `backend/server.py`：本地 HTTP 服务，提供前端和 Agent API。
- `backend/agent.py`：模型调用、提示词和返回结果校验。
- `backend/config.py`：读取本地模型配置。
- `contracts/`：Agent 返回格式。
- `tests/`：后端、配置、核心逻辑与界面测试。

这是独立运行的意桥项目，不依赖其他工程目录。不含未接入本项目的原生安装包工程、其他产品页面或家属端。
当前后端是轻量本地开发服务，不是已部署的生产服务；当前前端是 Web 界面，不是已经打包好的 Android/iOS App。

## 本地注视选择试用

默认使用左右眼动，不用校准。打开前置摄像头后，选项显示时向左看选 1，向右看选 2，保持约 0.65 秒。居中、闭眼和丢失追踪时不选；持续看同一侧不会重复提交。个人校准仅供想用屏幕注视位置的用户选择。两种模式均使用 MediaPipe 关键点，本地计算，不加载 ONNX。

## 配置真实模型
复制 `.env.example` 为 `.env`，填写 `YIQIAO_AGENT_API_KEY`、`YIQIAO_AGENT_BASE_URL` 和 `YIQIAO_AGENT_MODEL`，重启服务。
真实配置仅填写在已被 Git 忽略的 `.env` 中，`.env.example` 保持空白模板。
三项配置默认全部留空，未填完整时使用本地固定需求树，页面明确标注本地演示。
`YIQIAO_AGENT_BASE_URL` 填服务商的 API 基础地址（如需 `/v1` 则包含它），不要填写完整的 `/chat/completions` 地址；后端会自动追加该路径。
接口需要支持本项目使用的 `/chat/completions` 与 `response_format: json_object`。不要把 `.env` 或密钥放进前端。
填齐配置只表示可以尝试连接，需实际对话验证；收到有效模型响应后，页面才显示“模型代理 · 已响应”。

Agent 复用现有两个接口：`GET /api/agent/config` 检查配置是否完整，`POST /api/agent/turn` 接收 `messages` 和可选的 `currentTurn`（当前问题或待确认计划）。后端将当前页面内容与最新回应一起交给模型，校验后只返回二选一问题或待确认计划。返回计划不会自动执行，仍由用户在页面确认后触发本机朗读或页面内提醒；手机执行器尚未接入。
模型调用集中在 `backend/agent.py` 的 `call_model`，以后更换服务商或接入其他模型协议可从这里适配。模型调用失败时保留当前需求，不会静默切换成本地演示。
失败后仍通过二选一提供“重试理解 / 修改需求”，支持说“重试”；重试复用同一份输入，不重复添加对话。密钥、限流、网络、超时和无效回复分别显示可操作的提示，不返回服务商原始错误或密钥。
每个新需求使用独立的模型上下文，本次对话记录仍可查看。发送模型的历史限制在最近 24 条、16000 字符以内。关闭“朗读问题和选项”不会关闭用户确认的“替我说话”任务。

## 当前功能状态
- 圆形摄像头预览、输入方式独立开关、文字/选项输入、多轮确认、返回与暂停已接入。
- 保留本机朗读与页面内提醒。页面关闭后，页面内提醒不继续运行。
- 眼部与动作交互是实验功能，需要真实设备与使用者测试；不能把开启摄像头等同于精准眼动。
- 手机执行器尚未接入，跨应用任务不会显示为已成功执行。

## 中文录音识别与构音适配

本项目已将工作包中的 Whisper 路线接入当前 Python 后端：浏览器上传原始录音，经本机独立语音服务转写，再由使用者核对、修改并放入输入框。点击发送后才进入 Agent。普通浏览器语音入口仍保留，语音流程与视线选择独立。

**当前状态：通用中文识别可运行；已使用 CSD 的 8 段中文预览录音完成一次数数任务弱标注微调并导出权重，但尚无正式中文构音识别准确率结论。** 预览录音没有逐句转写、说话人或医院对应编号，不能把数数任务文本视为已核验的实际发言。实验模型标记为 `deployment_ready: false`，不会启用为前端构音适配模式。正式适配仍需已核验的录音标注及独立评测。详见 [实验范围与复现方法](./speech_training/README.md#csd-615-中文预览实验)。

首次安装推理环境（Python 3.10+，推荐 3.12）：

```powershell
py -3.12 -m venv .venv-speech
.venv-speech/Scripts/python.exe -m pip install -r requirements-speech.txt
.venv-speech/Scripts/python.exe prepare_speech.py
```

最后一步显式下载官方多语言中文底座到 `models/speech/whisper-small`，运行中的健康检查和录音请求不自动下载模型。本次联调环境已安装依赖并准备好该底座，无需重复下载。

之后正常双击“启动意桥.cmd”：本地依赖及底座存在时会自动启动语音侧服务；在“输入与偏好 → 语音识别”选择“通用中文模型”。点击开始录音，可停顿，完成后点击“说完了，识别”，核对转写后再发送。录音时长上限约一分钟，达到上限只停止录音，由用户决定识别或取消。取消、暂停、切换模式均不会发送未确认的录音。识别失败会提示，不会静默改用其他模型。

也可独立运行 `.venv-speech/Scripts/python.exe start_speech.py --port 8788`。`.env` 可配置 `YIQIAO_SPEECH_URL=http://127.0.0.1:8788`、`YIQIAO_SPEECH_MODEL`（通用 CT2 模型目录）、`YIQIAO_SPEECH_ADAPTED_MODEL`（中文构音 CT2 模型目录）；模型目录留空采用默认通用目录，构音目录留空会明确显示未训练。设置 `YIQIAO_SPEECH_AUTOSTART=0` 可关闭自动启动。

接入接口为 `GET /api/speech/config` 和 `POST /api/speech/transcribe?mode=general|dysarthric`，后者使用原始音频请求体，支持 WAV/WebM/Ogg/MP4；模型服务只允许本机访问，解码后统一为 16kHz 单声道，保留停顿，超过60秒拒绝处理而不静默截断。返回的 `confidence=null` 表示未进行置信度校准。

中文训练和对照工具位于 [speech_training](./speech_training/README.md)。需要真实、已授权且逐句标注的中文构音录音，按录音时段划分 train/validation/test；支持从多语言 `openai/whisper-small` 或保留中文词表的 TORGO 检查点继续训练，拒绝 `.en` 英语专用模型。
要继续使用工作包评测脚本指定的英文构音检查点，可将下方训练命令的 `--base-model` 改为 `kesbeast23/torgo-dysarthric-whisper-small`。工具会实际检查模型配置与中文词表；不满足多语言规格时会拒绝训练，需要使用多语言底座。两条路线都需要中文标注数据，不能仅修改语言参数替代训练。

```powershell
.venv-speech/Scripts/python.exe -m pip install -r speech_training/requirements.txt
.venv-speech/Scripts/python.exe -m speech_training validate --manifest speech_data/zh.jsonl
.venv-speech/Scripts/python.exe -m speech_training train --manifest speech_data/zh.jsonl --base-model openai/whisper-small --output models/speech/zh-hf --device cuda
.venv-speech/Scripts/python.exe -m speech_training export --checkpoint models/speech/zh-hf --output models/speech/zh-ct2
.venv-speech/Scripts/python.exe -m speech_training evaluate --manifest speech_data/zh.jsonl --baseline models/speech/whisper-small --adapted models/speech/zh-ct2 --output speech_runs/comparison.json
```

训练完成且导出后，设置 `YIQIAO_SPEECH_ADAPTED_MODEL=models/speech/zh-ct2` 并重启服务，再在页面选择中文构音适配模型。对照报告比较同一批保留测试音频上的 CER、逐句转写和各说话人统计，不用 Agent 补全结果冒充语音识别精度。示例清单只表示数据格式，不是可用于训练的数据。

## 测试
后端：`python -m unittest discover -s tests -p "test_*.py"`
核心逻辑：`node --test tests/core.test.mjs`
录音界面：`npm run test:speech`（模拟麦克风和模型，不调用真实模型）。语音解码完整测试使用 `.venv-speech/Scripts/python.exe -m unittest discover -s tests -p "test_*.py"`。
界面：先 `npm install`，再 `npm run test:ui`。Windows 默认使用已安装的 Edge；其他环境可设置 BROWSER_PATH 或安装 Playwright Chromium。普通测试使用假模型和模拟设备，即使本机已有真实配置，也不调用付费模型。

真实模型联调（显式运行，会产生 API 用量）：配置 `.env` 后执行 `npm run test:live`。它通过真实页面验证二选一澄清、修改提醒、确认后触发、下一需求隔离、朗读任务与手机能力边界，结果和截图保存在 `.test-output/live/`。测试只发送虚构需求；朗读引擎使用模拟实现，不开启摄像头或麦克风，不能代替真实设备验收。
