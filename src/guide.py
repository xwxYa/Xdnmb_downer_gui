COOKIE_GUIDE = """获取 Cookie 方法（只需 PHPSESSID 与 userhash，程序自动提取）：

方法一：浏览器控制台 document.cookie（最快，推荐）
1. 浏览器访问 https://www.nmbxd1.com 并登录（确保已启用饼干）
2. 按 F12 打开开发者工具，切换到 Console（控制台）
3. 输入 document.cookie 回车（若浏览器拦截粘贴，先输入 allow pasting 回车）
4. 复制全部输出，粘贴到顶部 Cookie 输入框，点击“保存”

方法二：开发者工具 Application / 存储手抄
1. 按 F12 切到 Application（应用）-> 左侧 Cookies -> https://www.nmbxd1.com
2. 分别复制 PHPSESSID 与 userhash 的 Value
3. 按格式填入：PHPSESSID=xxxxx; userhash=xxxxx 后点击“保存”

方法三：Cookie-Editor 等扩展导出 JSON
1. 在 X岛 页面点开扩展 -> Export（导出 JSON 数组）
2. 直接整段粘贴到顶部 Cookie 输入框，点击“保存”即可自动解析
"""

UUID_GUIDE = """获取订阅 UUID（订阅 ID）方法：

方式一：手机端 X岛 客户端直接查看（最省事，推荐）
- 蓝岛：侧边栏「订阅」-> 右上角齿轮 ->「自定义订阅 ID」；或右上角菜单「设置」->「订阅 ID 管理」
- 氢岛：底栏「收藏」-> 右上角人头齿轮图标 ->「配置订阅ID」中查看「订阅id」
- 黎明岛：底栏「个人」->「通用设置」-> 顶部「订阅ID」
- 紫岛：侧边栏「设定」->「配置」->「订阅 ID」

方式二：电脑浏览器网页端抓包查看
1. 浏览器访问 https://www.nmbxd1.com 并进入“订阅”页面
2. 按 F12 打开开发者工具，切换到 Network（网络）并按 F5 刷新
3. 筛选框搜索 feed/uuid
4. 复制请求 URL 中的 UUID：
   例如 https://api.nmb.best/Api/feed/uuid/XXXXXXXX/page/1
   其中的 XXXXXXXX 即为你的订阅 UUID
"""
