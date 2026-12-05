import copy
import hashlib
import json
import os
import re
from .network import Network


class XdnmbException(Exception):
    """X岛 API 业务异常"""


def normalize_cookie_header(cookie: str) -> str:
    """规范化 Cookie 请求头为标准分号分隔格式"""
    if not cookie:
        return ""
    cookie = cookie.strip()
    if ";" in cookie:
        return cookie
    parts = [p.strip() for p in cookie.split() if "=" in p]
    return "; ".join(parts) if parts else cookie


def parse_cookie_fields(raw_cookie: str):
    """从完整 Cookie 字符串或浏览器扩展导出的 JSON 数组中提取 PHPSESSID 与 userhash"""
    phpsessid = None
    userhash = None
    text = (raw_cookie or "").strip()

    # 兼容 Cookie-Editor 等扩展导出的 JSON 数组格式
    if text.startswith("["):
        try:
            items = json.loads(text)
            if isinstance(items, list):
                for item in items:
                    if isinstance(item, dict):
                        name = str(item.get("name", "")).strip()
                        val = str(item.get("value", "")).strip()
                        if name == "PHPSESSID":
                            phpsessid = val
                        elif name == "userhash":
                            userhash = val
                return phpsessid, userhash
        except json.JSONDecodeError:
            pass

    normalized = text.replace("; ", ";").replace(" ", ";")
    for item in normalized.split(";"):
        if "=" in item:
            key, value = item.split("=", 1)
            key, value = key.strip(), value.strip()
            if key == "PHPSESSID":
                phpsessid = value
            elif key == "userhash":
                userhash = value
    return phpsessid, userhash


def parse_thread_id(raw: str) -> int:
    """从纯数字、No.xxxx 或 X岛网址中提取串 ID"""
    text = str(raw or "").strip()
    if "/t/" in text:
        m = re.search(r"/t/(\d+)", text)
        if not m:
            raise ValueError("无法从网址中提取串 ID")
        return int(m.group(1))
    m_no = re.fullmatch(r"(?:>>)?\s*no\.?\s*(\d+)", text, flags=re.IGNORECASE)
    if m_no:
        return int(m_no.group(1))
    if not text.isdigit():
        raise ValueError(f"无效的串 ID 或网址: {raw}")
    return int(text)


class Xdnmb:
    def __init__(self, cookie: str, s: Network = None) -> None:
        self.s = s if s is not None else Network({})
        self.s.changeHeader({"cookie": normalize_cookie_header(cookie)})
        self.err = None

    def _get_json(self, url: str):
        resp = self.s.get(url)
        status = getattr(resp, "status_code", None)
        if isinstance(status, int) and status != 200:
            raise XdnmbException(f"接口请求失败（HTTP {status}），请稍后重试")
        try:
            return resp.json()
        except Exception as e:
            code_tip = f"HTTP {status}" if isinstance(status, int) else "未知状态"
            raise XdnmbException(f"接口返回了非 JSON 内容（{code_tip}），可能遇到站点维护或限流") from e

    def po(self, id, page):
        url = f"https://api.nmb.best/Api/po/id/{id}/page/{page}"
        r = self._get_json(url)
        self.success(r)
        if not isinstance(r, dict):
            raise XdnmbException(f"接口返回异常数据: {r}")
        return self.remove_tips(r)

    def all(self, id, page):
        url = f"https://api.nmb.best/Api/thread/id/{id}/page/{page}"
        r = self._get_json(url)
        self.success(r)
        if not isinstance(r, dict):
            raise XdnmbException(f"接口返回异常数据: {r}")
        return self.remove_tips(r)

    def subscribe(self, uuid, use_cache=False):
        def single(page):
            url = f"https://api.nmb.best/Api/feed/uuid/{uuid}/page/{page}"
            r = self._get_json(url)
            self.success(r)
            return r

        uuid_hash = hashlib.md5(str(uuid).encode("utf-8")).hexdigest()[:12]
        cache_key = f"subscribe_{uuid_hash}"

        if use_cache:
            cached = self.cache(cache_key)
            if isinstance(cached, list) and cached:
                return cached

        fin = []
        seen_ids = set()
        i = 1
        t = single(i)

        if not t or not isinstance(t, list):
            self.cache(cache_key, [])
            return []

        while isinstance(t, list) and len(t) > 0:
            added = 0
            for item in t:
                item_id = item.get("id")
                if item_id not in seen_ids:
                    seen_ids.add(item_id)
                    fin.append(item)
                    added += 1
            if added == 0:
                break
            i += 1
            t = single(i)

        self.cache(cache_key, fin)
        return fin

    def get_subscribe_list(self, uuid, use_cache=False):
        raw_list = self.subscribe(uuid, use_cache=use_cache)
        formatted_list = []
        for item in raw_list:
            content = item.get("content", "")
            content_clean = re.sub(r"<br\s*/?>", " ", content, flags=re.IGNORECASE)
            content_clean = re.sub(r"<[^>]+>", "", content_clean).strip()
            formatted_list.append({
                "id": item.get("id", 0),
                "title": item.get("title", "无标题") or "无标题",
                "content": content,
                "content_preview": content_clean[:120] + ("..." if len(content_clean) > 120 else ""),
                "img": item.get("img", ""),
                "ext": item.get("ext", ""),
                "time": item.get("now", item.get("time", item.get("Time", ""))),
            })
        return formatted_list

    def add_feed(self, uuid, tid):
        url = f"https://api.nmb.best/api/addFeed?uuid={uuid}&tid={tid}"
        r = self.s.post(url, headers={"Content-Type": "application/x-www-form-urlencoded"})
        if r.status_code == 200:
            response_text = r.text.strip()
            try:
                result = json.loads(response_text)
            except json.JSONDecodeError:
                result = response_text
            if result == "订阅大成功→_→":
                return True
            raise XdnmbException(f"添加订阅失败: {response_text}")
        raise XdnmbException(f"添加订阅失败，HTTP状态码: {r.status_code}")

    def del_feed(self, uuid, tid):
        url = f"https://api.nmb.best/api/delFeed?uuid={uuid}&tid={tid}"
        r = self.s.post(url, headers={"Content-Type": "application/x-www-form-urlencoded"})
        if r.status_code == 200:
            response_text = r.text.strip()
            try:
                result = json.loads(response_text)
            except json.JSONDecodeError:
                result = response_text
            if result == "取消订阅成功!":
                return True
            raise XdnmbException(f"删除订阅失败: {response_text}")
        raise XdnmbException(f"删除订阅失败，HTTP状态码: {r.status_code}")

    def get_by_id(self, id):
        url = f"https://api.nmb.best/Api/ref/id/{id}"
        r = self._get_json(url)
        self.success(r)
        return r

    def get_all(self, id, handle, p=1, fin=None):
        fin = list(fin) if fin is not None else []
        try:
            r = handle(id, p)
            fin.append(r)
            p += 1
            while len(r.get("Replies", [])) != 0:
                r = handle(id, p)
                if len(r.get("Replies", [])) == 0:
                    break
                fin.append(r)
                p += 1
        except Exception:
            self.err = self.transform(fin) if fin else None
            raise
        return fin

    def get_with_cache(self, id, handle, force_refresh=False):
        cache_key = f"{id}_{handle.__name__}"
        c = False if force_refresh else self.cache(cache_key)
        if isinstance(c, list) and len(c) > 0:
            fin = self.get_all(id, handle, p=len(c) + 1, fin=c)
        else:
            fin = self.get_all(id, handle)

        if len(fin) > 1:
            self.cache(cache_key, fin[:-1])
        elif force_refresh:
            self.clear_cache(cache_key)
        return self.transform(fin)

    @staticmethod
    def get_cache_info(thread_id, mode="all", cache_dir=".log") -> dict:
        m = "po" if mode == "po" else "all"
        path = os.path.join(cache_dir, f"{thread_id}_{m}.json")
        if not os.path.exists(path):
            return {"exists": False, "pages": 0, "replies": 0, "mode": m, "thread_id": int(thread_id)}
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, list) and data:
                replies = sum(len(p.get("Replies", [])) for p in data if isinstance(p, dict))
                return {
                    "exists": True,
                    "pages": len(data),
                    "replies": replies,
                    "mode": m,
                    "thread_id": int(thread_id),
                }
        except Exception:
            pass
        return {"exists": False, "pages": 0, "replies": 0, "mode": m, "thread_id": int(thread_id)}

    @staticmethod
    def success(r):
        error_msg = None
        if isinstance(r, str):
            error_msg = r.strip() or "未知错误"
        elif isinstance(r, dict) and "success" in r and r["success"] is False:
            error_msg = str(r.get("error", "未知错误")).strip()
        if error_msg is not None:
            if "该串不存在" in error_msg:
                raise XdnmbException("虚空下载不可取，该串不存在")
            if "必须登入领取饼干后才可以访问" in error_msg or "饼干" in error_msg:
                raise XdnmbException(f"饼干失效或未设置：{error_msg}")
            raise XdnmbException(f"接口返回错误: {error_msg}")
        return r

    @staticmethod
    def transform(fin):
        if not fin:
            raise XdnmbException("未获取到任何串数据")
        result = copy.deepcopy(fin[0])
        replies = list(result.get("Replies", []))
        seen_ids = {reply.get("id") for reply in replies if "id" in reply}
        for page_data in fin[1:]:
            for reply in page_data.get("Replies", []):
                rid = reply.get("id")
                if rid is None or rid not in seen_ids:
                    if rid is not None:
                        seen_ids.add(rid)
                    replies.append(reply)
        result["Replies"] = replies
        return result

    @staticmethod
    def remove_tips(fin):
        AD_REPLY_ID = 9999999
        if isinstance(fin, dict) and "Replies" in fin:
            fin["Replies"] = [r for r in fin["Replies"] if r.get("id") != AD_REPLY_ID]
        return fin

    @staticmethod
    def clear_cache(id, cache_dir=".log"):
        path = os.path.join(cache_dir, f"{id}.json")
        try:
            if os.path.exists(path):
                os.remove(path)
        except Exception:
            pass

    @staticmethod
    def cache(id, fin=None):
        os.makedirs(".log", exist_ok=True)
        path = os.path.join(".log", f"{id}.json")
        if fin is None:
            try:
                with open(path, "r", encoding="utf-8") as f:
                    return json.load(f)
            except (FileNotFoundError, json.JSONDecodeError):
                return False
            except Exception:
                return False
        else:
            try:
                with open(path, "w", encoding="utf-8") as f:
                    json.dump(fin, f, ensure_ascii=False, indent=2)
            except Exception:
                pass
