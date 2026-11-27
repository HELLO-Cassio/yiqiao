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

## 配置真实模型
复制 `.env.example` 为 `.env`，填写 `YIQIAO_AGENT_API_KEY`、`YIQIAO_AGENT_BASE_URL` 和 `YIQIAO_AGENT_MODEL`，重启服务。
接口需要支持本项目使用的 `/chat/completions` 与 JSON 输出格式。不要把 `.env` 或密钥放进前端。
没有密钥时使用本地固定需求树，页面明确标注本地演示；填入密钥也不等于服务已经连接成功，需实际对话验证。

## 当前功能状态
- 圆形摄像头预览、输入方式独立开关、文字/选项输入、多轮确认、返回与暂停已接入。
- 保留本机朗读与页面内提醒。页面关闭后，页面内提醒不继续运行。
- 眼部与动作交互是实验功能，需要真实设备与使用者测试；不能把开启摄像头等同于精准眼动。
- 手机执行器尚未接入，跨应用任务不会显示为已成功执行。

## 测试
后端：`python -m unittest discover -s tests -p "test_*.py"`
核心逻辑：`node --test tests/core.test.mjs`
界面：先 `npm install`，再 `npm run test:ui`。Windows 默认使用已安装的 Edge；其他环境可设置 BROWSER_PATH 或安装 Playwright Chromium。测试使用假模型和模拟设备，不调用付费模型。
