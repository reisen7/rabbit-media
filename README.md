# Rabbit Media

本地视频库浏览和播放服务，后端使用 FastAPI，前端是 `static/` 下的原生 HTML/CSS/JavaScript。服务会扫描本地视频文件，提供列表、搜索、标签、缩略图、播放、转码和字幕生成接口。

## 环境要求

- Python 3.9+
- uv
- ffmpeg / ffprobe，需要在系统 `PATH` 中可用
- 可选：NVIDIA GPU + CUDA 版 PyTorch，用于加速 Whisper 字幕生成

## 安装依赖

项目使用 uv 管理依赖：

```powershell
uv sync
```

## 基础配置

复制示例配置：

```powershell
Copy-Item config.json.example config.json
```

常用配置项：

- `server.port`：服务端口，默认 `3000`
- `cache.dir`：缓存目录，默认 `.cache`
- `server.maxActiveLiveTranscodes`：实时转码最大并发数
- `tags.keywords`：文件名关键词打标签规则
- `subtitles.languages`：允许的字幕语言
- `subtitles.targetLanguage`：Whisper 识别后翻译字幕的目标语言，默认 `zh`
- `subtitles.languageHints`：按文件名推断字幕语言的关键词
- `whisper.gpu`：是否使用 GPU 跑 Whisper
- `whisper.device`：GPU 设备编号，例如 `0`

CPU 字幕配置示例：

```json
"whisper": {
  "gpu": false,
  "device": 0
}
```

GPU 字幕配置示例：

```json
"whisper": {
  "gpu": true,
  "device": 0
}
```

`config.json` 是本地配置，不提交 Git；`config.json.example` 用于提交默认结构。

## 视频和缓存目录

- 视频文件建议放在 `assets/` 下，
- 缓存统一写入 `.cache/`
- 本地模型文件放在 `models/`

## 启动

```powershell
uv run python run.py
```

启动后访问：

```text
http://localhost:3000
```

## 后台管理

后台管理页面：

```text
http://localhost:3000/admin
```

```text
账号：admin
密码：admin
```

