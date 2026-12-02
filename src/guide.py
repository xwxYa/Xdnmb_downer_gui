COOKIE_GUIDE = """手动获取 Cookie 方法：

方法一：开发者工具 Console（推荐）
1. 浏览器访问 https://www.nmbxd1.com 并登录
2. 按 F12 打开开发者工具，切换到 Console（控制台）
3. 输入 document.cookie 回车并复制全部输出
4. 粘贴到顶部 Cookie 输入框，点击“保存”

方法二：开发者工具 Application / Storage
1. 左侧选择 Cookies -> https://www.nmbxd1.com
2. 复制 PHPSESSID 与 userhash 的值
3. 填入：PHPSESSID=xxxxx; userhash=xxxxx
"""

UUID_GUIDE = """获取订阅 UUID 方法：

1. 浏览器访问 https://www.nmbxd1.com 并进入“订阅”页面
2. 按 F12 打开开发者工具，切换到 Network（网络）并刷新
3. 搜索包含 feed/uuid/ 的请求
4. 从 URL 中复制 UUID：
   例如 https://api.nmb.best/Api/feed/uuid/XXXXXXXX/page/1
   其中的 XXXXXXXX 即为你的订阅 UUID
"""
