# Source Protocol v1 (JSON Lines) / 数据源协议 v1（JSON Lines）

English | [简体中文](#简体中文)

---

## English

`music-vault` uses a **unified subprocess + JSON Lines (`stdin`/`stdout`) protocol** for both built-in and external metadata/lyrics sources. Any language that can read/write UTF-8 lines on standard I/O (Python, Node.js, Go, Rust, shell scripts, etc.) can implement a source.

### 1. Directory Layout & `source.json`

A source is a directory containing `source.json` and your executable/script:

```json
{
  "schemaVersion": 1,
  "id": "community.example",
  "name": "Example Source",
  "version": "1.0.0",
  "author": "alice",
  "homepage": "https://example.com",
  "description": "Metadata and lyrics from Example.",
  "capabilities": ["metadata", "cover", "lyrics"],
  "supportsDetail": false,
  "command": ["{python}", "source.py"],
  "persistent": false,
  "timeoutSec": 20,
  "rateLimitMs": 0,
  "settings": [
    {
      "key": "apiKey",
      "label": "API Key",
      "type": "password",
      "default": "",
      "secret": true,
      "description": "Stored locally outside the syncable workspace."
    }
  ]
}
```

- **Placeholders in `command`**:
  - `{python}` expands to the host app's Python executable (reuses `requests` in the app environment with zero extra setup).
  - `{source_dir}` expands to the directory containing `source.json` (also used as the subprocess working directory).
- **`persistent`**:
  - `false` (default): read one request line from `stdin`, write one response line to `stdout`, exit.
  - `true`: loop over `stdin` lines so batch scraping reuses a single subprocess.
- **`rateLimitMs`**: minimum interval between requests enforced by the host.
- **`settings`**: rendered automatically in the Source Manager UI. Fields with `"secret": true` or `"type": "password"` are stored in the OS local cache directory (`source_secrets.json`) and never written to the workspace or `state.json`.

### 2. Wire Format (UTF-8 JSON Lines)

- **Request (`stdin`)**:
  ```json
  {"id":"req_1","action":"searchMetadata","payload":{"title":"Song","artist":"Artist","artists":["Artist"],"album":"","durationMs":210000,"keyword":"Song Artist"},"settings":{},"context":{"proxyUrl":"","userAgent":"music-vault/0.3.0"}}
  ```
- **Response (`stdout`)**:
  - Success: `{"id":"req_1","ok":true,"result":...}`
  - Error: `{"id":"req_1","ok":false,"error":{"code":"HTTP_503","message":"Service unavailable"}}`
- **Debug logs (`stderr`)**: Any text written to `stderr` is captured and displayed in the built-in Source Tester without corrupting `stdout`.
- **Proxy**: When configured in Settings, `proxyUrl` is passed both inside `context.proxyUrl` and via `HTTP_PROXY` / `HTTPS_PROXY` / `ALL_PROXY`.

### 3. Supported Actions

| Action | Payload | Result |
| :--- | :--- | :--- |
| `searchMetadata` | `SearchQuery` | Array of `MetadataCandidate` (`id`, `title`, `artists[]`, `composers[]`, `album`, `albumArtists[]`, `trackNumber`, `trackTotal`, `discNumber`, `discTotal`, `year`, `genres[]`, `durationMs`, `coverUrl`, `coverHeaders?`, `comment`, `summary?`, `extra?`) |
| `getMetadataDetail` | Selected `MetadataCandidate` | Enriched `MetadataCandidate` (called only when `supportsDetail: true`) |
| `searchLyrics` | `SearchQuery` | Array of `LyricsCandidate` (`id`, `title`, `artists[]`, `album`, `durationMs`, `hasSynced`, `hasTranslation`, `languages?`, `summary?`, `extra?`) |
| `getLyrics` | Selected `LyricsCandidate` | One of three formats below |

#### Three Lyrics Return Formats
1. **LRC + optional multi-language translations**:
   ```json
   {"format":"lrc","lang":"ja","origin":"Example #1","lrc":"[00:12.34]Original","translations":{"zh":"[00:12.34]Translation"}}
   ```
2. **Plain text**:
   ```json
   {"format":"plain","lang":"","origin":"Example #1","plain":"Line 1\nLine 2"}
   ```
3. **Structured lines** (supports ruby annotations):
   ```json
   {"format":"structured","lang":"ja","origin":"Example #1","lines":[{"startMs":12340,"endMs":15000,"text":"夜空","ruby":"{夜空|よぞら}","translations":{"zh":"夜空"}}]}
   ```

### 4. Minimal Examples

**Python (one-shot, ~20 lines):**
```python
import json, sys

req = json.loads(sys.stdin.readline())
action = req.get("action")
payload = req.get("payload") or {}
print(f"Handling {action}", file=sys.stderr)

if action == "searchLyrics":
    result = [
        {
            "id": "1",
            "title": payload.get("title", ""),
            "artists": payload.get("artists", []),
            "hasSynced": True,
            "extra": {"lrc": "[00:01.00]Hello world"},
        }
    ]
elif action == "getLyrics":
    result = {"format": "lrc", "lrc": (payload.get("extra") or {}).get("lrc", "")}
else:
    result = []

print(json.dumps({"id": req["id"], "ok": True, "result": result}, ensure_ascii=False), flush=True)
```

**Node.js (one-shot, ~20 lines):**
```javascript
const fs = require("fs");
const line = fs.readFileSync(0, "utf8").trim();
const req = JSON.parse(line);
console.error("Handling", req.action);

let result = [];
if (req.action === "searchMetadata") {
  result = [{ id: "1", title: req.payload.title || "Demo", artists: ["Demo Artist"] }];
}
process.stdout.write(JSON.stringify({ id: req.id, ok: true, result }) + "\n");
```

---

## 简体中文

`music-vault` 对内置源与外部源采用完全相同的 **统一子进程 + JSON Lines（`stdin`/`stdout`）协议**。任何能通过标准输入输出读写 UTF-8 行的语言（Python、Node.js、Go、Rust、Shell 等）都可以直接编写数据源。

### 1. 目录结构与 `source.json`

每个源是一个独立目录，包含 `source.json` 与可执行脚本/程序：

- **`command` 占位符**：
  - `{python}`：自动替换为宿主软件的 Python 可执行文件（直接复用内置 `requests`，零额外依赖）。
  - `{source_dir}`：自动替换为 `source.json` 所在目录（同时作为子进程工作目录）。
- **`persistent`**：
  - `false`（默认）：读一行 `stdin` → 打印一行 `stdout` → 退出。
  - `true`：循环读取 `stdin`，批量刮削时复用单个常驻子进程。
- **`rateLimitMs`**：最小请求间隔（毫秒），由宿主统一节流（如 MusicBrainz 设为 `1100` ms）。
- **`settings`**：软件自动渲染配置表单。标记为 `"secret": true` 或 `"type": "password"` 的字段只保存在本机缓存目录 `source_secrets.json`，不会写入工作区或 `state.json`。

### 2. 通信格式（UTF-8 JSON Lines）

- **请求（`stdin`）**：每行一条 JSON，含 `id`、`action`、`payload`、`settings`、`context`（含 `proxyUrl` 与 `userAgent`）。
- **响应（`stdout`）**：成功返回 `{"id":"...","ok":true,"result":...}`，失败返回 `{"id":"...","ok":false,"error":{"code":"...","message":"..."}}`。
- **调试日志（`stderr`）**：子进程写入 `stderr` 的内容会被宿主自动收集并在「源测试与调试」面板中展示，绝不污染 `stdout`。
- **代理透传**：设置代理后同时通过 `context.proxyUrl` 与 `HTTP_PROXY` / `HTTPS_PROXY` / `ALL_PROXY` 环境变量生效。

### 3. 支持的 `action` 与三种歌词返回形态

- `searchMetadata` / `getMetadataDetail`（仅当 `supportsDetail: true` 时调用）
- `searchLyrics` / `getLyrics`（支持三种返回形态：`lrc` 原文+可选多语种翻译 LRC、`plain` 纯文本、`structured` 结构化逐行含可选 `{汉字|假名}` 注音）。

参考内置源位于 `src/music_vault/sources/builtin/`（`musicbrainz`、`itunes`、`lrclib`），均可直接作为模板复制改造。
