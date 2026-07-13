# WorkBuddy 下载器（IDM 风格 · 零依赖）

一个用 **Python 标准库**实现的多线程分块下载器，界面与体验接近 IDM（Internet Download Manager）：
支持**多线程加速**、**断点续传**、**实时进度/速度/剩余时间**、**批量链接**、**按任务暂停/继续/取消**。

**零第三方依赖**，只要有 Python + tkinter 即可运行；也可一键打包成 Windows exe。

---

## 快速开始

1. 装 Python 3.7+，安装时**务必勾选 "tcl/tk and IDLE"**（tkinter 随附）和 **"Add python.exe to PATH"**。
2. 把本目录解压到目标位置，例如 `D:\systemFile\desktop\workspace\cocos_demo`。
3. 双击 `main.py`（或在目录内命令行 `python main.py`）即可打开界面。
4. 点「＋ 添加链接」粘贴下载地址 → 开始下载。

> 想直接双击运行、不装 Python？见文末「打包成 Windows EXE」一节，用 `build_exe.bat` 一键生成 `WorkBuddyDownloader.exe`。

---

## 一、功能特性

| 功能 | 说明 |
|------|------|
| 多线程分块下载 | 基于 HTTP `Range`，把文件切成多段并行下载；服务器支持时显著提速 |
| 断点续传 | 暂停后继续、程序关闭后重开仍可接着下（`.parts` 状态文件记录进度） |
| 实时进度 | 每任务独立进度条 + 已下/总大小 + 实时速度 + 剩余时间(ETA) |
| 批量添加 | 一次性粘贴多个链接（每行一个） |
| 任务管理 | 单任务：暂停/继续、取消、删除；全局：全部开始/暂停/取消、清空已完成 |
| 保存目录 | 可设**全局默认目录**；**每个任务也可单独指定目录**；默认目录自动记忆（`config.json`） |
| 线程数 | 1–16 可调，改动同样记进 `config.json` |
| 哈希校验 | 预留 SHA256 等校验接口（代码层支持，GUI 后续可接） |

---

## 二、运行方式

### Windows（本机）
```bat
python main.py
```
> 若提示找不到 python，请用 `py main.py` 或完整路径 `C:\Python311\python.exe main.py`。

### Linux / macOS
```bash
python3 main.py
# 若缺 tkinter：sudo apt install python3-tk   (Debian/Ubuntu)
```

### 命令行（无界面）自测
```bash
python downloader.py <下载链接> [保存目录] [线程数]
# 例：python downloader.py https://example.com/bigfile.zip ./downloads 8
```

### 保存目录怎么选（重点）
- **全局目录**：点工具栏「选择目录」设一个默认下载位置，之后所有新任务都下到这里；该选择会写入 `config.json`，**下次启动自动沿用**。
- **每个任务单独选**：点「＋ 添加链接」粘贴链接时，弹窗底部「保存目录」区默认勾选"使用默认目录"；**取消勾选**后即可点「浏览」为**这批链接**单独指定一个目录（不受全局目录影响）。
- 线程数（1–16）改动同样会记进 `config.json`。
- `config.json` 在首次设置后自动生成于程序所在目录，内容形如：
  ```json
  {"save_dir": "D:\\systemFile\\desktop\\workspace\\downloads", "num_threads": 4}
  ```

---

## 三、断点续传说明

- **暂停 / 继续**：程序运行中暂停，进度保留在内存，点"继续"立刻接续。
- **关闭后重开**：下载过程中会在目标文件同目录生成 `文件名.parts` 状态文件，记录各分块已下载偏移。
  重新打开程序、再次添加**相同链接与保存目录**时，会自动读取 `.parts` 从断点继续，不从头下载。
- 下载完成后 `.parts` 会自动删除。

---

## 四、加速的前提（重要）

> **能否提速，取决于目标服务器是否支持 `Range` 分块请求。**

- 支持 `Range`（返回 `Accept-Ranges: bytes` / `206 Partial Content`）：自动多线程并行，明显加速。
- 不支持 `Range`：自动退化为单线程顺序下载——**照样能下，只是不会更快**。
- 带**登录鉴权、防盗链(Referer)、动态签名(token)** 的资源需要额外处理，本工具暂未内置 Cookie/Header 自定义（可按需扩展）。

---

## 五、文件结构

```
cocos_demo/
├── main.py          # 图形界面入口（tkinter）
├── downloader.py    # 下载核心引擎（多线程分块 + 断点续传）
├── build_exe.bat    # 一键打包成 Windows exe（本机双击）
├── requirements.txt  # 依赖说明（零依赖）
└── README.md        # 本文件
```

---

## 六、可扩展方向（按需自取）

- GUI 增加「新建/重命名/另存为」、下载完成通知音、系统托盘。
- 引擎增加自定义请求头（Referer / Cookie / User-Agent）、代理、限速、磁力/直链嗅探。
- 增加下载队列、计划任务、历史记录与导入导出。

---

## 七、打包成 Windows EXE（双击运行）

> **必须在你本机 Windows 上执行**：PyInstaller 的产物是平台相关的，云端 Linux 沙箱打不出 Windows exe。

**方式一（一键脚本）**：把 `build_exe.bat` 放到 `cocos_demo` 目录，双击即可。生成的 exe 在 `dist\WorkBuddyDownloader.exe`。

**方式二（手动命令）**：在 `cocos_demo` 目录内打开 cmd / PowerShell 执行：
```bat
python -m pip install pyinstaller
python -m PyInstaller --onefile --noconsole --name WorkBuddyDownloader --clean main.py
```

| 参数 | 作用 |
|------|------|
| `--onefile` | 打包成单个 exe（无附带文件夹） |
| `--noconsole` | 隐藏启动时的黑色控制台窗口（GUI 程序标配） |
| `--name` | exe 文件名 |
| `--clean` | 清掉上次打包缓存，避免脏构建 |

> 注意：
> - 本机 Python 安装时需**勾选 tcl/tk**（tkinter 随附），否则打包/运行会报 `No module named _tkinter`。
> - `--noconsole` 下若程序有未捕获异常，窗口会直接闪退无提示；本程序入口已包 `try/except` 并打印堆栈，便于排查。
> - 部分杀毒软件会**误报** PyInstaller 打包的 exe，属常见现象，将 `dist\WorkBuddyDownloader.exe` 加入白名单即可。
"# download" 
