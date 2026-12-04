import datetime
import os
import re
from .api import Xdnmb, XdnmbException, normalize_cookie_header, parse_cookie_fields, parse_thread_id
from .config import ConfigStore
from .exporter import Epub, TXT, Markdown, mkdir, sanitize_folder_name
from .filter import ContentFilter


def parse_extra_po_hashes(raw) -> list:
    """解析额外 PO 饼干列表（支持字符串或可迭代对象，按中英文逗号/分号/空白分隔，去重保序）"""
    if not raw:
        return []
    if isinstance(raw, str):
        tokens = re.split(r"[\s,，;；]+", raw.strip())
    else:
        tokens = []
        for item in raw:
            tokens.extend(re.split(r"[\s,，;；]+", str(item).strip()))

    result = []
    seen = set()
    for token in tokens:
        cleaned = re.sub(r"^po[:：]\s*", "", token.strip(), flags=re.IGNORECASE)
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            result.append(cleaned)
    return result


def filter_replies_by_po_hashes(fin: dict, extra_hashes: list):
    """按主楼 user_hash + 额外饼干白名单过滤回复，返回 (过滤后回复列表, 生效白名单列表)"""
    whitelist = []
    seen = set()
    main_hash = (fin.get("user_hash") or "").strip()
    if main_hash:
        whitelist.append(main_hash)
        seen.add(main_hash)
    for h in extra_hashes:
        if h not in seen:
            whitelist.append(h)
            seen.add(h)

    allowed = set(whitelist)
    kept = [
        r for r in fin.get("Replies", [])
        if (r.get("user_hash") or "").strip() in allowed
    ]
    return kept, whitelist


class DownloadService:
    """GUI 与 CLI 共用的统一业务服务层"""

    def __init__(self, conf: ConfigStore = None):
        self.conf = conf or ConfigStore("Xdnmb")
        self.content_filter = ContentFilter()

    def get_saved_cookie(self) -> str:
        val, _ = self.conf.load("cookie", "cookie")
        if not val:
            return ""
        cookie_str = val
        if ";" not in cookie_str and "%" not in cookie_str and "_" in cookie_str:
            cookie_str = cookie_str.replace("_", "%")
        return normalize_cookie_header(cookie_str)

    def save_cookie(self, raw_cookie: str) -> str:
        phpsessid, userhash = parse_cookie_fields(raw_cookie)
        if not phpsessid or not userhash:
            raise ValueError("Cookie 中未找到必需的 PHPSESSID 或 userhash 字段")
        standard = f"PHPSESSID={phpsessid}; userhash={userhash}"
        self.conf.add("cookie", "cookie", standard)
        self.conf.save()
        return standard

    def get_saved_uuid(self) -> str:
        val, _ = self.conf.load("subscription", "uuid")
        return val or ""

    def save_uuid(self, uuid: str) -> str:
        uuid = uuid.strip()
        if uuid:
            self.conf.add("subscription", "uuid", uuid)
            self.conf.save()
        return uuid

    def apply_filters(self, replies, auto=False, smart=False, manual_reviewer=None, log_cb=None):
        def _log(msg):
            if log_cb:
                log_cb(msg)

        filtered = list(replies)
        if auto:
            filtered, info = self.content_filter.filter_auto(filtered, max_length=25)
            _log(f"自动过滤短回复：移除 {info['filtered']} 条，剩余 {info['remaining']} 条")
        if smart:
            filtered, info = self.content_filter.filter_smart(filtered)
            _log(f"智能过滤无意义回复：移除 {info['filtered']} 条，剩余 {info['remaining']} 条")
        if manual_reviewer is not None:
            candidates = self.content_filter.get_filter_candidates(filtered, max_length=25)
            if candidates:
                _log(f"进入手动审核：共 {len(candidates)} 条待确认")
                to_delete = manual_reviewer(candidates) or []
                for idx in sorted(set(to_delete), reverse=True):
                    if 0 <= idx < len(filtered):
                        del filtered[idx]
                _log(f"手动审核完成：删除 {len(set(to_delete))} 条")
            else:
                _log("没有需要手动审核的回复")
        return filtered

    def export_thread(
        self,
        fin: dict,
        thread_id: int,
        client: Xdnmb,
        formats: list,
        md_path_type: str = "relative",
        output_dir: str = ".tmp",
        log_cb=None,
    ) -> list:
        def _log(msg):
            if log_cb:
                log_cb(msg)

        mkdir(output_dir)
        raw_title = fin.get("title") or f"串_{thread_id}"
        if raw_title == "无标题":
            raw_title = f"无标题_{thread_id}"
        content = fin.get("content", "")
        replies = fin.get("Replies", [])
        thread_url = f"https://www.nmbxd1.com/t/{thread_id}"
        both_md = "md_online" in formats and "md_local" in formats
        generated = []

        if "epub" in formats:
            _log("正在生成 EPUB...")
            e = Epub(raw_title, thread_url, output_dir=output_dir)
            e.plugin(client.s)
            e.cover(content)
            e.add_text(
                f"来自{thread_url}<br />版权归属原作者及X岛匿名版<br />"
                "请勿用于违法用途，仅供学习交流使用，请在24小时内删除<br />"
                "本文档由 Xdnmb_downer 生成",
                "来源声明",
            )
            for reply in replies:
                pics = (
                    ["https://image.nmb.best/image/" + reply["img"] + reply.get("ext", "")]
                    if reply.get("img") else None
                )
                e.add_text(reply.get("content", ""), reply.get("title", "无标题"), pics)
            out = e.finish()
            generated.append(out)
            _log(f"EPUB 已生成: {out}")

        if "txt" in formats:
            _log("正在生成 TXT...")
            t = TXT(raw_title, output_dir=output_dir)
            t.add(
                f"来自{thread_url}\n版权归属原作者及X岛匿名版\n"
                "请勿用于违法用途，仅供学习交流使用，请在24小时内删除\n"
                "本文档由 Xdnmb_downer 生成"
            )
            t.add(content)
            for reply in replies:
                t.add("\n——————————")
                t.add(reply.get("content", ""))
            out = t.finish()
            generated.append(out)
            _log(f"TXT 已生成: {out}")

        if "md_online" in formats:
            _log("正在生成 Markdown (在线图片)...")
            m = Markdown(raw_title, thread_url, mode="online", output_dir=output_dir)
            m.plugin(client.s)
            m.add_cover(content)
            for reply in replies:
                pics = (
                    ["https://image.nmb.best/image/" + reply["img"] + reply.get("ext", "")]
                    if reply.get("img") else None
                )
                m.add_text(reply.get("content", ""), reply.get("title", "无标题"), pics)
            out = m.finish()
            generated.append(out)
            _log(f"Markdown (在线) 已生成: {out}")

        if "md_local" in formats:
            _log("正在生成 Markdown (本地图片)...")
            suffix = "_local" if both_md else ""
            m = Markdown(
                raw_title, thread_url,
                mode="local", path_type=md_path_type,
                output_dir=output_dir, filename_suffix=suffix,
            )
            m.plugin(client.s)
            m.add_cover(content)
            for reply in replies:
                pics = (
                    ["https://image.nmb.best/image/" + reply["img"] + reply.get("ext", "")]
                    if reply.get("img") else None
                )
                m.add_text(reply.get("content", ""), reply.get("title", "无标题"), pics)
            out = m.finish()
            generated.append(out)
            _log(f"Markdown (本地) 已生成: {out}")

        return generated

    def download_single(
        self,
        cookie: str,
        raw_id: str,
        formats: list,
        mode: str = "all",
        custom_title: str = "",
        md_path_type: str = "relative",
        filter_auto: bool = False,
        filter_smart: bool = False,
        manual_reviewer=None,
        extra_po_hashes=None,
        output_dir: str = ".tmp",
        log_cb=None,
    ) -> dict:
        def _log(msg):
            if log_cb:
                log_cb(msg)

        thread_id = parse_thread_id(raw_id)
        client = Xdnmb(cookie)
        extra_hashes = parse_extra_po_hashes(extra_po_hashes)
        if extra_hashes:
            handler = client.all
            _log(
                f"拉取串 No.{thread_id}（模式：多 PO 过滤，拉取全串；额外饼干：{', '.join(extra_hashes)}）..."
            )
        else:
            handler = client.po if mode == "po" else client.all
            _log(f"拉取串 No.{thread_id}（模式：{'只看PO' if mode == 'po' else '所有回复'}）...")
        fin = client.get_with_cache(thread_id, handler)
        if custom_title:
            fin["title"] = custom_title
        fin["id"] = thread_id

        orig_count = len(fin.get("Replies", []))
        _log(f"获取完成：{orig_count} 条回复 | 标题：{fin.get('title')}")

        if extra_hashes:
            fin["Replies"], whitelist = filter_replies_by_po_hashes(fin, extra_hashes)
            _log(
                f"多 PO 过滤完成（白名单：{', '.join(whitelist)}）：保留 {len(fin['Replies'])}/{orig_count} 条回复"
            )

        if filter_auto or filter_smart or manual_reviewer is not None:
            fin["Replies"] = self.apply_filters(
                fin["Replies"],
                auto=filter_auto,
                smart=filter_smart,
                manual_reviewer=manual_reviewer,
                log_cb=log_cb,
            )

        files = self.export_thread(
            fin, thread_id, client, formats,
            md_path_type=md_path_type, output_dir=output_dir, log_cb=log_cb,
        )
        return {
            "thread_id": thread_id,
            "title": fin.get("title"),
            "original_replies": orig_count,
            "kept_replies": len(fin.get("Replies", [])),
            "files": files,
        }

    def download_batch(
        self,
        cookie: str,
        threads: list,
        formats: list,
        mode: str = "all",
        md_path_type: str = "relative",
        filter_auto: bool = False,
        filter_smart: bool = False,
        manual_reviewer=None,
        output_root: str = ".tmp",
        log_cb=None,
        progress_cb=None,
    ) -> dict:
        def _log(msg):
            if log_cb:
                log_cb(msg)

        ts = datetime.datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
        batch_dir = os.path.join(output_root, f"订阅_{ts}")
        mkdir(batch_dir)

        client = Xdnmb(cookie)
        handler = client.po if mode == "po" else client.all
        total = len(threads)
        success, failed = 0, []

        for idx, item in enumerate(threads, 1):
            tid = int(item["id"])
            preview_src = item.get("content") or item.get("title") or f"串_{tid}"
            if progress_cb:
                progress_cb(idx - 1, total, f"正在下载 [{idx}/{total}] No.{tid}")
            try:
                fin = client.get_with_cache(tid, handler)
                if filter_auto or filter_smart or manual_reviewer is not None:
                    fin["Replies"] = self.apply_filters(
                        fin.get("Replies", []),
                        auto=filter_auto,
                        smart=filter_smart,
                        manual_reviewer=manual_reviewer,
                        log_cb=log_cb,
                    )
                folder_name = sanitize_folder_name(preview_src, max_length=80)
                thread_dir = os.path.join(batch_dir, f"{tid}_{folder_name}")
                self.export_thread(
                    fin, tid, client, formats,
                    md_path_type=md_path_type, output_dir=thread_dir,
                )
                success += 1
                _log(f"[{idx}/{total}] No.{tid} 下载成功")
            except Exception as e:
                failed.append({"id": tid, "error": str(e)})
                _log(f"[{idx}/{total}] No.{tid} 失败: {e}")

        if progress_cb:
            progress_cb(total, total, f"批量下载完成：成功 {success}，失败 {len(failed)}")

        return {
            "output_dir": batch_dir,
            "total": total,
            "success": success,
            "failed": failed,
        }

    def migrate_subscriptions(
        self,
        cookie: str,
        target_uuid: str,
        thread_ids: list,
        log_cb=None,
        progress_cb=None,
    ) -> dict:
        def _log(msg):
            if log_cb:
                log_cb(msg)

        client = Xdnmb(cookie)
        if progress_cb:
            progress_cb(0, max(1, len(thread_ids)), "读取目标 UUID 订阅列表用于去重...")
        target_list = client.get_subscribe_list(target_uuid, use_cache=False)
        target_ids = {int(t["id"]) for t in target_list}

        total = len(thread_ids)
        success, skipped, failed = 0, 0, []
        for idx, tid in enumerate(thread_ids, 1):
            tid = int(tid)
            if progress_cb:
                progress_cb(idx - 1, total, f"迁移 [{idx}/{total}] No.{tid}")
            if tid in target_ids:
                skipped += 1
                continue
            try:
                client.add_feed(target_uuid, tid)
                target_ids.add(tid)
                success += 1
                _log(f"迁移成功: No.{tid}")
            except Exception as e:
                failed.append({"id": tid, "error": str(e)})
                _log(f"迁移失败: No.{tid} -> {e}")

        if progress_cb:
            progress_cb(total, total, f"迁移完成：成功 {success}，跳过 {skipped}，失败 {len(failed)}")

        return {
            "total": total,
            "success": success,
            "skipped": skipped,
            "failed": failed,
        }
