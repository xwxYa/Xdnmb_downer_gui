# Xdnmb 下载器

X岛匿名版串归档与订阅管理工具，提供桌面端与轻量命令行工具，共用同一套核心引擎。

> 免责声明：本工具仅供学习交流使用，所下载及生成的文件版权归原作者与 X岛匿名版所有，请在 24 小时内删除。

---

## 核心特性

- **多格式导出**：支持 TXT、EPUB、Markdown（自动转义 `<...>` 防吞字）与 **X岛风格 HTML**（在线图 / 本地图均不互相覆盖）；HTML 版内置按页动态渲染（防万楼卡顿）、章节目录、串内搜索与 `<mark>` 关键词高亮、点击看原图、安科骰子还原、夜间模式与跨页 `>>No.` 悬浮预览。
- **双下载模式 & 多 PO 白名单 & 增量追更**：支持下载所有回复或只看 PO；内置按页增量缓存，串更新后直接再次下载即可从上次末页补录新楼层并覆写最新文件（全格式通用）；支持填写额外 PO 饼干，轻松解决错饼/碎饼续更或跑团多人合写漏楼问题。
- **离线书架 & 分类管理 & 自定义目录**：导出 HTML 时可选生成仿 X岛 综合线的离线书架首页（`index.html`），支持**同串去重（仅看最新版 / 折叠旧快照）**、桌面端自定义输出与书架根目录（与 CLI 共享）、新建分类、连带本地图批量搬家与删除，也可直接手动拖拽 `html/` 子文件夹并一键刷新同步。
- **智能内容过滤**：自动过滤短回复（≤25字且无图）、无意义词汇过滤（支持自定义词汇表持久化，英文忽略大小写）、GUI 弹窗逐条手动审核。
- **订阅批量下载 & 迁移**：支持实时关键词搜索、全选/反选/分页勾选、批量应用过滤规则、跨 UUID 迁移自动去重且保留源订阅。

---

## 快速开始

### 方式一：下载编译版（推荐）

在 Releases 下载单文件 `Xdnmb.exe`：
- **直接双击**：启动无边框桌面端 GUI；
- **终端带参数运行**：同一份 `Xdnmb.exe` 也可直接作为命令行工具使用（如 `Xdnmb.exe dl 51340998 -f epub`）。

### 方式二：拉取源码一键启动

- **Windows**：直接双击 `run_gui.bat`（首次运行自动创建 `.venv` 并安装轻量依赖，约数 MB，随后直接打开桌面端）；
- **Linux / macOS**：执行 `bash run_gui.sh`。

手动安装运行：
```bash
pip install -r requirements.txt
python app.py
```

---

## CLI 用法

如果只需要命令行，装一个 `pip install requests` 即可直接运行 `cli.py`：

```bash
# 保存 / 查看 Cookie（与 GUI 共享配置）
python cli.py cookie set "PHPSESSID=xxx; userhash=yyy"
python cli.py cookie show

# 单串下载（支持串号或完整链接；支持多 PO 白名单与离线书架）
python cli.py dl 51340998 -f txt,epub,html,md_local --po --filter auto,smart -t "自定义标题"
python cli.py dl 51340998 -f html_local --extra-po "AbC1234,XyZ5678" --index

# 订阅列表 / 批量下载 / 订阅迁移
python cli.py sub list --uuid YOUR_UUID
python cli.py sub dl --uuid YOUR_UUID --all -f html,epub --filter auto,smart --index
python cli.py sub migrate --from OLD_UUID --to NEW_UUID --all

# 重建离线 X岛 书架首页（手动增删或整理 html/ 后随时刷新）
python cli.py index

# 查看 / 设置 / 重置默认输出与书架根目录（与 GUI 共享）
python cli.py output show
python cli.py output set "D:\XdnmbArchive"
python cli.py output reset

# 管理无意义过滤词汇表
python cli.py words list
python cli.py words add "插眼"
python cli.py words reset
```

---

## 自行打包单文件 `.exe`

Windows 下直接双击 `build_exe.bat`，将自动调用 PyInstaller 生成单文件 `dist/Xdnmb.exe`。

