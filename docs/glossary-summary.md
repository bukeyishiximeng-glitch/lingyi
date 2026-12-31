# 聆译 · 游戏战术术语库（v0.7.1）实现汇总

- 日期：2026-12-31
- 工作区：`d:\AI 项目\lingyi`（**未提交 Git**，待独立 Agent 复测后由用户决定提交与发版）
- Python 环境：`D:\codex\game-voice-translator\.venv\Scripts\python.exe`
- 执行流：`/grill-me` 需求对齐 → `Gemini Neon (High)` 实现后端与 UI → `Gemini Helium (High)` 独立测试 → `Gemini Neon (High)` 独立盲审（抓出 1 高 + 4 中 + 3 低/词表问题）→ `Gemini Neon (High)` 全部修复并补齐回归测试

---

## 一、本次做了什么

1. **内置游戏战术词表（`pipeline/game_glossary.json`）**
   - 涵盖三大分类：`general`（通用）、`fps`（FPS）、`moba`（MOBA）。
   - **共 229 条内置双向词条**：`en → zh` 80、`zh → en` 49、`ja → zh` 19、`zh → ja` 17、`ko → zh` 17、`zh → ko` 17、`ru → zh` 15、`zh → ru` 15。
   - 针对韩语 `적`、日语 `敵` / `右` / `左` 等单字易歧义词标记 `"exact_only": true`，并补充具体战术短语（`적 발견`、`적군`、`右側`、`左側`、`敵いる`、`敵発見`），避免句内误伤正常表达；反向中文词条优先使用更自然的多字表达（如 `左边 → 左側`、`右边 → 右側`）。
2. **术语库核心引擎（`pipeline/glossary.py`）**
   - 数据结构与常量：`GLOSSARY_CATEGORIES`、`BUILTIN_GLOSSARY_PATH`、`MAX_CUSTOM_ENTRIES`（1000）、`MAX_TERM_LENGTH`（120）、`GlossaryEntry`（含 `exact_only`）、`GlossaryMatchResult`。
   - `GlossaryStore`：
     - `RLock` 线程安全、容错加载（文件缺失/损坏回退默认）、原子写入 `config/glossary.json`（临时文件 + `os.replace`，UTF-8 无 BOM）。
     - **写盘失败回滚**：`set_enabled` / `set_enabled_categories` / `upsert_custom_entry` / `delete_custom_entry` / `import_payload` 在 `save()` 抛 `OSError` 时自动恢复原内存状态并清理编译缓存。
     - **原子改键重命名**：`upsert_custom_entry(entry, previous_key=None)` 支持在同一把锁内基于 `normalize_phrase` 就地更新/替换旧键，微调标点/空格不误删，满容量（1000 条）也可就地重命名。
     - **匹配规则**：用户自定义 > 内置；整句归一化精确命中；长句内按最长短语优先、单遍联合正则替换；ASCII 字母数字首尾启用词边界保护（防止 `eco` 误命中 `second`）；句末标点统一剥离保证整句与句内行为一致；`exact_only` 仅整句匹配不参与句内替换。
   - `GlossaryProvider`（统一拦截层）：
     - 包装任意 `TranslationProvider`（离线 Argos 与百度/火山在线全部生效）。
     - 短句整句精确命中 **0 延迟直返**（跳过翻译引擎/API）；长句命中采用占位符保护 `[[LYTERM0]]`，译文回来还原并防止异常占位符残留。
3. **翻译链路与打包接入**
   - `app/gui.py`：启动初始化 `self.glossary_store = GlossaryStore(PROJECT_ROOT / "config" / "glossary.json")`，在 `_run_session()` 对对方与我方麦克风两处翻译器统一包装 `GlossaryProvider`。
   - `scripts/build_release.ps1`：`$addData` 并列纳入 `pipeline\game_glossary.json`（保持 UTF-8 BOM）。
4. **桌面桥接接口（`app/web_runtime.py`）**
   - `_snapshot()` 仅附带轻量 `glossary` 摘要（不随 120ms 轮询发送完整词表）。
   - 新增 8 个 `glossary_*` 命令：`glossary_list`、`glossary_set_enabled`、`glossary_set_categories`、`glossary_upsert`（支持可选 `previous_key`）、`glossary_delete`、`glossary_import`、`glossary_export`、`glossary_preview`（限制 1000 字符）。
   - 严格布尔参数校验 `_parse_bool_arg()`，拒绝 `"false"` / `1` 等非布尔值。
5. **独立侧边栏「术语库」页面（`web-demo/index.html` + `web-demo/desktop-bridge.js`）**
   - 左侧主导航与底部移动导航顺序：**`实时翻译` → `音色库` → `术语库` → `历史记录`**（书本图标 `#i-glossary`）。
   - **顶部总览卡**：总开关、**`自动跟随实时翻译方向`** 小角标提示、内置/自定义数量角标、导入 JSON / 导出 JSON。
   - **实时测试预览卡**：打开术语库时自动同步「实时翻译」当前语言方向；输入测试句展示 `精确命中` / `句内命中` / `未命中`（总开关关闭时明确提示「总开关已暂停」）、命中词条芯片与译文输出。
   - **筛选与列表**：分类筛选与启用分类复选框、`全部原文` / `全部译文` / `原文语言` / `译为` 筛选与编辑标签、仅看自定义筛选、220ms 防抖搜索、`+ 新增词条` 内联表单（默认语言对防碰撞）、`编辑` / `覆盖` / `删除`。
   - **安全与稳健性**：全部用户内容采用纯 DOM + `textContent`（无 XSS）；列表拉取带序号防并发乱序；保存改为单次原子 `glossary_upsert` + `glossarySaving` 防重入锁 + `glossaryEditToken` 会话校验；开关/分类请求失败自动回滚 UI 勾选态。
6. **回归测试（`tests/test_glossary.py`）**
   - 覆盖内置词表加载、自定义覆盖、整句 0 延迟短路、最长短语优先、ASCII 词边界、多语种 `ja/ko/ru -> zh`、占位符保护防残留、`exact_only` 防误伤、句末标点一致性、`previous_key` 满容量重命名、写盘 `OSError` 回滚、导入导出与非法入参拒绝、`web_runtime` 8 命令与严格布尔校验。

---

## 二、改动文件清单

- 新增：`pipeline/game_glossary.json`
- 新增：`pipeline/glossary.py`
- 新增：`tests/test_glossary.py`
- 新增：`docs/glossary-summary.md`（本汇总文本）
- 修改：`app/gui.py`
- 修改：`app/web_runtime.py`
- 修改：`web-demo/index.html`
- 修改：`web-demo/desktop-bridge.js`
- 修改：`scripts/build_release.ps1`

---

## 三、验收命令（供独立 Agent 复测使用）

```powershell
# 1. 全量单元测试（预期：115/115 通过，exit 0）
& "D:\codex\game-voice-translator\.venv\Scripts\python.exe" -m unittest discover -s tests -p "test_*.py" -v

# 2. 单独跑术语库测试
& "D:\codex\game-voice-translator\.venv\Scripts\python.exe" -m unittest discover -s tests -p "test_glossary.py" -v

# 3. Python 字节码语法检查
& "D:\codex\game-voice-translator\.venv\Scripts\python.exe" -m py_compile pipeline/glossary.py app/gui.py app/web_runtime.py tests/test_glossary.py

# 4. JS 语法检查
& "D:\alma\alma-server\runtime\node.exe" --check "d:\AI 项目\lingyi\web-demo\desktop-bridge.js"

# 5. PowerShell 5.1 打包脚本 UTF-8 BOM 与 AST 解析
$p = "d:\AI 项目\lingyi\scripts\build_release.ps1"
$e = $null
[System.Management.Automation.Language.Parser]::ParseFile($p, [ref]$null, [ref]$e) | Out-Null
Write-Output ("AST errors: " + $e.Count)

# 6. Diff 空白与冲突标记检查
git -C "d:\AI 项目\lingyi" diff --check
```

### 当前已验证结果
- `unittest discover`：**115/115 通过（OK）**（注：此结果在补入 49 条反向词条及侧边栏顺序微调前实跑；交由独立 Agent 复测时请重新执行上方全量命令）
- `py_compile`：通过（exit 0）
- `node --check web-demo/desktop-bridge.js`：通过（exit 0）
- `scripts/build_release.ps1`：UTF-8 BOM + AST 0 错误（exit 0）
- `git diff --check`：通过（exit 0）

---

## 四、已知边界 / 待独立复测关注点
- 代码尚未提交 Git，待独立 Agent 复测及用户打开软件验收后决定是否提交与打包 `v0.7.1`。
- WebView2 端 `glossary_preview` 目前仅做轻量术语层预览（`translator=None`，不强制加载大模型，避免阻塞 UI）。
- `config/webview/` 为本地运行时缓存目录，提交时切勿纳入 Git。
- 尚未执行 `v0.7.1` PyInstaller 打包与真实游戏语音联调。
