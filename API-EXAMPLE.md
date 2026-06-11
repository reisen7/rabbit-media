# API 接口说明

默认服务地址为 `http://localhost:3000`。所有 `file` 参数都使用索引里的相对路径，不要传本机绝对路径。

## 缓存任务通用规则

- `file`: 支持精确视频路径，例如 `assets/sample.mp4`；也支持索引目录或前缀，例如 `assets`。
- `force=1`: 忽略已有缓存，重新生成。
- `status=1`: 只查询当前批量任务状态，不启动新任务。
- `stop=1`: 请求当前批量任务停止。已经启动的单个字幕/AI 子任务会尽量自然结束，批量任务不再继续处理后续视频。
- 精确文件路径返回单文件状态；目录/前缀路径返回批量任务状态。

## AI 标签缓存

### 生成单个视频或目录前缀

```http
GET /api/cache/ai-tags?file=assets/sample.mp4
GET /api/cache/ai-tags?file=assets
GET /api/cache/ai-tags?file=assets&force=1
```

AI 标签优先使用 `config.json` 中的 `ollama.url` 和 `aiTags.model` 生成；未配置或调用失败时，会回退为文件名、媒体信息和标签关键词生成的本地缓存。

单文件响应示例：

```json
{
  "cache": "ai-tags",
  "status": "processing",
  "active": true,
  "tags": [],
  "source": "ollama",
  "details": "requesting Ollama vision model"
}
```

目录/前缀响应示例：

```json
{
  "cache": "ai-tags",
  "status": "running",
  "running": true,
  "total": 12,
  "queued": 12,
  "ready": 0,
  "skipped": 0,
  "failed": 0,
  "scope": "assets",
  "force": false
}
```

### 全量批量任务

```http
GET /api/cache/ai-tags/all
GET /api/cache/ai-tags/all?status=1
GET /api/cache/ai-tags/all?stop=1
GET /api/cache/ai-tags/all?force=1
```

## 字幕缓存

### 生成单个视频或目录前缀

```http
GET /api/cache/subtitles?file=assets/sample.mp4&lang=auto
GET /api/cache/subtitles?file=assets&lang=auto
GET /api/cache/subtitles?file=assets&lang=auto&force=1
```

字幕缓存使用内嵌的 `embedded_auto_ai_subtitle` 流程。`lang` 是源语言，未传时读取 `config.json` 的 `subtitles.language`；翻译目标语言读取 `subtitles.targetLanguage`。

单文件响应示例：

```json
{
  "cache": "subtitles",
  "status": "ready",
  "source": "embedded_auto_ai_subtitle",
  "active": false,
  "translated": true,
  "subtitleLanguage": "auto",
  "targetLanguage": "zh",
  "cueCount": 128
}
```

### 全量批量任务

```http
GET /api/cache/subtitles/all?lang=auto
GET /api/cache/subtitles/all?status=1
GET /api/cache/subtitles/all?stop=1
GET /api/cache/subtitles/all?lang=auto&force=1
```

## 批量任务状态字段

```json
{
  "cache": "subtitles",
  "status": "running",
  "running": true,
  "total": 120,
  "queued": 119,
  "ready": 1,
  "skipped": 0,
  "failed": 0,
  "currentIndex": 1,
  "currentFile": "assets/sample.mp4",
  "lastError": null,
  "scope": "all",
  "force": false,
  "language": "auto",
  "startedAt": "2026-06-10T03:00:00Z",
  "finishedAt": null,
  "logs": []
}
```

`status` 可能值：

- `idle`: 尚未启动。
- `running`: 正在处理。
- `stopping`: 已收到停止请求。
- `stopped`: 已停止。
- `completed`: 本轮批量任务结束。
