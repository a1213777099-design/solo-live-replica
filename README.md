# SOLO直播 · 复刻版

连接抖音直播间，把话术读出来并播放到指定输出设备（例如 VB-CABLE，再由直播伴侣送进直播间）。语音引擎有两种：`cloud` 在线语音（无需显卡）和 `indextts` 本地 IndexTTS 2.5。

## 启动

双击 `start.bat`，或在本目录执行：

```
python run.py            # 启动后自动打开无地址栏的浏览器窗口
python run.py --no-browser
```

界面地址：`http://127.0.0.1:8765`

## 功能

- **直播间连接**：粘贴抖音直播间链接（`live.douyin.com/房间号`、`v.douyin.com` 短链等），程序用 Edge/Chrome 打开页面并注入采集脚本，实时读取弹幕、进场、点赞、关注、礼物。只允许抖音域名（以及本机测试页）的页面跳转。
- **话术朗读**：话术库按「分组 → 话术」保存，文本按逗号、顿号、分号、换行自动分段，逐段合成并播放。快捷键：空格开始/停止，←/→ 上一段/下一段。
- **自动回复**：弹幕命中关键词预设才播报（不含 AI 生成）；进场/点赞/关注/礼物各有一组回复文案，带冷却时间和防重复。可配置屏蔽词、白名单、节奏、是否播报昵称、队列策略。
- **语音队列**：单线程顺序合成，弹幕回复优先于事件回复，优先于试听和朗读；相同文本+音色+参数会命中缓存；可随时停止。

## 配置

`config.json`（与 `start.bat` 同目录）：

| 字段 | 说明 |
| --- | --- |
| `host` / `port` | 后端监听地址，默认 `127.0.0.1:8765` |
| `browser_path` | Edge/Chrome 可执行文件 |
| `browser_debug_port` | 浏览器调试端口，默认 9333 |
| `tts_engine` | `cloud`（在线语音，默认配置）或 `indextts`（本地 IndexTTS） |
| `indextts_python` | 运行语音引擎的 Python（需带 torch 与 IndexTTS 依赖） |
| `indextts_entry` | IndexTTS 适配器脚本路径 |
| `indextts_model_dir` | IndexTTS 模型目录 |
| `indextts_port` | 语音引擎端口，默认 5011 |
| `system_voice_dir` | 系统音色目录（wav/mp3 均可） |

运行数据（话术、规则、设置、语音缓存、浏览器配置）保存在 `data/`。

## 与原程序的差异

- 没有 AI 大模型回复，弹幕只有命中关键词预设才会播报。
- 在线语音走微软 Edge 朗读（免费、无需密钥），不是原程序的私有云 TTS；没有积分、ASR、话术生成等模块。
- 朗读由后端直接播放到输出设备（原程序的朗读是浏览器播放）。
- 弹幕采集依赖抖音网页结构，抖音改版后可能需要更新 `app/collector_script.js` 里的选择器。

## 在线语音（无需显卡）

`tts_engine` 设为 `cloud` 时使用 `app/cloud_tts.py`，通过 `edge-tts` 调用微软 Edge 朗读接口：6 个中文音色，语速可调，音频返回后转成 24kHz WAV 再播放。需要联网。

依赖装在项目自己的虚拟环境里（不改动原程序目录）：

```
python -m venv --system-site-packages .venv
.venv\Scripts\python.exe -m pip install edge-tts
```

`start.bat` 会优先使用 `.venv\Scripts\python.exe`。

## 本机验证情况

已验证：

- 后端接口、话术增删改查、直播间链接解析。
- 浏览器连接与弹幕采集：用内置测试直播间（`http://127.0.0.1:8765/fake-live`）跑通「连接 → 采集 → 规则 → 入队」。
- 自动回复规则、语音队列（优先级、缓存、取消）用桩引擎验证通过。
- 界面加载与主要交互，无控制台报错。
- 在线语音：接口返回 6 个中文音色，合成约 4 秒得到 24kHz WAV，任务走到「合成完成」。

未能在本机验证：

- 播放到输出设备：这台机器没有任何音频输出端点，需要先装虚拟声卡（VB-CABLE）并重启。
- 本地 IndexTTS 合成：显卡 GTX 750 Ti（compute capability 5.0）不被随包 torch 2.8 支持（要求 sm_61 及以上），合成时返回 `CUDA error: no kernel image is available for execution on the device`。
