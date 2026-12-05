# Xdnmb 下载器

X岛匿名版串归档与订阅管理工具，提供**桌面端（GUI）**与**轻量命令行（CLI）**双模使用体验。

> 免责声明：本工具仅供学习交流使用，所下载及生成的文件版权归原作者与 X岛匿名版所有，请在 24 小时内删除。

---

## 界面预览

### 桌面端 · 单串下载

支持串号 / 完整网址 / `No.xxxx`、多 PO 白名单、本地分页缓存提示、6 种格式导出与内容过滤：

![单串下载主界面](./assets/images/gui_single.png)

<details>
<summary>点击展开更多预览：深色主题「离线书架管理」 &amp; 导出的仿 X岛 离线书架首页</summary>

#### 桌面端 · 离线书架管理（暖炭黑深色主题）
支持自定义输出与书架根目录、新建分类、同串仅看最新版、连带本地图批量搬家与删除：

![离线书架管理深色界面](./assets/images/gui_archive_dark.png)

#### 导出效果 · 仿 X岛 离线归档书架（双击 `index.html` 直接离线浏览）

原味 X岛 视觉风格，支持分类侧栏、关键词搜索高亮、同串去重折叠旧快照、夜间模式与字号跨页记忆：

![离线归档书架首页](./assets/images/offline_shelf.png)

</details>

---

## 核心特性

- **多格式导出**：支持 TXT、EPUB、Markdown与HTML。
- **双下载模式 & 多 PO 白名单 & 增量追更**：支持下载所有回复或只看 PO；内置按页增量缓存，串更新后直接再次下载即可从上次末页补录新楼层并覆写最新文件；支持填写额外 PO 饼干，轻松解决错饼/碎饼续更或跑团合写漏楼问题。
- **离线书架 & 分类管理 & 自定义目录**：导出 HTML 时可选生成仿 X岛 综合线的离线书架首页（`index.html`），支持**同串去重（仅看最新版 / 折叠旧快照）**、桌面端与 CLI 共享自定义输出根目录、新建分类、连带本地图撞名安全搬家与清理。
- **智能内容过滤**：自动过滤短回复（≤25字且无图）、无意义词汇过滤（自定义词汇表持久化，自动保护带图回复）、GUI 弹窗逐条手动审核（支持 `D`/`K`/`Esc` 快捷键与刷新恢复）。
- **订阅批量下载 & 迁移**：支持实时关键词搜索、全选/反选/分页勾选、批量应用过滤规则、跨 UUID 迁移自动去重且保留源订阅。

---

## 快速开始

### 方式一：下载编译版（推荐）

前往 [Releases](https://github.com/xwxYa/Xdnmb_downer_gui/releases) 下载单文件 `Xdnmb.exe`：
- **直接双击**：启动桌面端 GUI；
- **终端带参数运行**：同一份 `Xdnmb.exe` 亦可直接作为命令行工具使用（如 `Xdnmb.exe dl No.51340998 -f epub,html_local --index`）。

### 方式二：拉取源码一键启动

- **Windows**：直接双击 `run_gui.bat`（首次运行自动创建 `.venv` 并安装轻量依赖，随后直接打开桌面端）；
- **Linux / macOS**：执行 `bash run_gui.sh`。

手动安装运行：
```bash
pip install -r requirements.txt
python app.py
```

---

## 新手必看：获取 Cookie 与订阅 UUID

### 一、如何获取 Cookie（使用下载/订阅功能必填）

本工具只需要 Cookie 中的 **`PHPSESSID`** 与 **`userhash`** 两个字段；保存一次后会自动持久化，无需每次重填。支持直接粘贴以下**任意一种**格式，程序会自动提取所需字段：

#### 方法 1：浏览器控制台 `document.cookie`（最快，推荐）
1. 在电脑浏览器打开并登录 [https://www.nmbxd1.com](https://www.nmbxd1.com)（确保已领取/启用饼干，可以正常看串）；
2. 按 `F12` 打开开发者工具，切换到顶部 **Console（控制台）** 标签；
3. 输入 `document.cookie` 后按回车（Chrome/Edge 首次粘贴命令若提示安全拦截，先输入 `allow pasting` 回车即可）；
4. 复制输出出来的整段字符串，粘贴到软件顶部的 **全局 Cookie** 输入框中，点击 **保存**（左侧圆点变绿即生效）。

#### 方法 2：开发者工具手抄字段
1. 在 X岛 页面按 `F12`，切换到 **Application（应用）**（Firefox 为 **存储**）；
2. 左侧展开 **Cookies** → 点选 `https://www.nmbxd1.com`；
3. 分别复制 `PHPSESSID` 和 `userhash` 对应的 Value；
4. 按 `PHPSESSID=你的值; userhash=你的值` 粘贴进顶部输入框并点击 **保存**。

#### 方法 3：浏览器 Cookie 插件导出（如 Cookie-Editor）
1. 在 X岛 页面打开 Cookie-Editor 等插件，点击 **Export（导出为 JSON）**；
2. 直接将整段 JSON 数组粘贴进顶部 Cookie 输入框并点击 **保存**（程序原生支持自动解析 JSON 数组）。

---

### 二、如何获取订阅 UUID（仅「订阅批量下载 / 订阅迁移」需要）

#### 方式 1：从手机端 X岛 客户端直接查看（最省事，推荐）

各大主流 X岛 第三方客户端都能直接查看自己的订阅 ID（即订阅 UUID），点击下方对应客户端查看图文指引：

<details open>
<summary><b>蓝岛</b>（两种入口：订阅页右上角齿轮 / 设置 → 订阅 ID 管理）</summary>

1. **入口一**：侧边栏点击 **订阅** → 右上角 **齿轮图标** → 在「自定义订阅 ID」弹窗中查看；
2. **入口二**：首页右上角菜单点击 **设置** → 找到 **订阅 ID 管理** 查看。

<img src="./assets/images/蓝岛.jpg" alt="蓝岛查看订阅ID" width="460" />

</details>

<details>
<summary><b>氢岛</b>（收藏 → 右上角人头齿轮 → 订阅id）</summary>

1. 点击底部导航栏 **收藏**；
2. 点击右上角 **人头齿轮图标**，在弹出的「配置订阅ID」窗口中直接复制 **订阅id**。

<img src="./assets/images/氢岛.jpg" alt="氢岛查看订阅ID" width="320" />

</details>

<details>
<summary><b>黎明岛</b>（个人 → 通用设置 → 订阅ID）</summary>

1. 点击底部导航栏 **个人** → 进入 **通用设置**；
2. 顶部第一栏即为 **订阅ID**。

<img src="./assets/images/黎明岛.jpg" alt="黎明岛查看订阅ID" width="460" />

</details>

<details>
<summary><b>紫岛</b>（设定 → 配置 → 订阅 ID）</summary>

1. 打开左侧边栏点击 **设定** → 进入 **配置**；
2. 向下找到 **订阅 ID** 一栏即可查看。

<img src="./assets/images/紫岛.jpg" alt="紫岛查看订阅ID" width="520" />

</details>

#### 方式 2：电脑浏览器网页端查看
1. 浏览器访问 [https://www.nmbxd1.com](https://www.nmbxd1.com) 并进入 **订阅** 页面；
2. 按 `F12` 打开开发者工具，切换到 **Network（网络）** 标签并按 `F5` 刷新页面；
3. 在顶部筛选框输入 `feed/uuid`；
4. 点击筛选出的请求，在请求 URL（形如 `https://api.nmb.best/Api/feed/uuid/XXXXXXXX/page/1`）中复制 `XXXXXXXX` 这一段即可。

---

## CLI 命令行用法

如果只需要命令行，装一个 `pip install requests` 即可直接运行 `cli.py`（Windows 编译版可直接把 `python cli.py` 替换为 `Xdnmb.exe`）：

```bash
# 保存 / 查看 Cookie（与 GUI 共享配置）
python cli.py cookie set "PHPSESSID=xxx; userhash=yyy"
python cli.py cookie show

# 单串下载（支持纯数字、No.xxxx、>>No.xxxx 或完整链接；支持多 PO 白名单、离线书架与 --force 强制重拉）
python cli.py dl No.51340998 -f txt,epub,html,md_local --po --filter auto,smart -t "自定义标题"
python cli.py dl 51340998 -f html_local --extra-po "AbC1234,XyZ5678" --index --force

# 订阅列表 / 批量下载（同样支持 --force 忽略分页缓存）/ 订阅迁移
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
