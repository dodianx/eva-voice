# EvaVoice 安卓客户端

AI 数字人软件的安卓语音客户端（纯语音链路），与 `backend/voice` 中转服务配套：
GLM-Realtime 对话大脑 + SQLite 记忆 + JWT 鉴权；音色克隆走百炼 CosyVoice（后端侧）。

## 云端打包（无需电脑）
推送到 main 分支后，GitHub Actions 自动编译 debug APK 并发布到 Releases，
手机打开 Releases 页面即可下载安装。

## 使用
1. 先启动后端（backend/voice，docker compose up -d）。
2. App 里填后端地址（如 `ws://192.168.1.10:8000`）和用户 ID，点「开始通话」。
3. 首次会申请麦克风权限；通话由前台服务承载，锁屏不中断。

## 结构
- `MainActivity.kt` — 极简测试界面：换 JWT、启停通话
- `voice/VoiceRelayClient.kt` — WebSocket 客户端（断线自动重连）
- `voice/AudioEngine.kt` — 麦克风采集（AEC/降噪）与语音播放
- `voice/VoiceService.kt` — 前台服务，连接两端
