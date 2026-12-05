import datetime
from html import escape as xml_escape
import os
import re
import shutil
from urllib.parse import quote as url_quote
from .api import Xdnmb, XdnmbException, normalize_cookie_header, parse_cookie_fields, parse_thread_id
from .config import ConfigStore
from .exporter import Epub, TXT, Markdown, HtmlExporter, mkdir, rebuild_html_catalog, sanitize_folder_name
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

    def get_output_dir(self) -> str:
        return self.conf.get_output_dir(".tmp")

    def save_output_dir(self, raw_path: str) -> str:
        cleaned = str(raw_path or "").strip().strip('"').strip("'")
        if not cleaned or cleaned in (".", "./.tmp", ".\\.tmp", ".tmp"):
            cleaned = ".tmp"
        if os.path.isfile(cleaned):
            raise ValueError("目标路径是一个已存在的文件，请选择文件夹路径")
        try:
            os.makedirs(cleaned, exist_ok=True)
        except Exception as e:
            raise ValueError(f"无法创建或访问该目录: {e}") from e
        return self.conf.set_output_dir(cleaned)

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
        html_output_dir: str = "",
        po_hashes=None,
        index_href: str = "",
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
        main_pics = (
            ["https://image.nmb.best/image/" + fin["img"] + fin.get("ext", "")]
            if fin.get("img") else None
        )
        replies = fin.get("Replies", [])
        thread_url = f"https://www.nmbxd1.com/t/{thread_id}"
        both_md = "md_online" in formats and "md_local" in formats
        generated = []

        if "epub" in formats:
            _log("正在生成 EPUB...")
            e = Epub(raw_title, thread_url, output_dir=output_dir)
            e.plugin(client.s)
            e.cover(content, pics=main_pics)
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
            def _epub_img_progress(done, total, failed):
                step = 1 if total <= 10 else 5
                if done == 1 or done == total or done % step == 0:
                    _log(f"EPUB 配图进度 {done}/{total}（成功 {done - failed} / 失败 {failed}）")
            out = e.finish(progress_cb=_epub_img_progress)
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
            m.add_cover(content, pics=main_pics)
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
            md_img_total = (1 if main_pics else 0) + sum(1 for r in replies if r.get("img"))
            md_img_done = 0
            md_step = 1 if md_img_total <= 10 else 5
            m.add_cover(content, pics=main_pics)
            if main_pics:
                md_img_done += 1
                st = m.img_stats
                _log(f"Markdown 本地图进度 {md_img_done}/{md_img_total}（新下 {st['downloaded']} / 跳过 {st['skipped']} / 失败 {st['failed']}）")
            for reply in replies:
                pics = (
                    ["https://image.nmb.best/image/" + reply["img"] + reply.get("ext", "")]
                    if reply.get("img") else None
                )
                m.add_text(reply.get("content", ""), reply.get("title", "无标题"), pics)
                if pics:
                    md_img_done += 1
                    if md_img_done == 1 or md_img_done == md_img_total or md_img_done % md_step == 0:
                        st = m.img_stats
                        _log(f"Markdown 本地图进度 {md_img_done}/{md_img_total}（新下 {st['downloaded']} / 跳过 {st['skipped']} / 失败 {st['failed']}）")
            out = m.finish()
            generated.append(out)
            _log(f"Markdown (本地) 已生成: {out}")

        want_html_online = "html" in formats or "html_online" in formats
        want_html_local = "html_local" in formats
        both_html = want_html_online and want_html_local
        html_dir = html_output_dir or output_dir

        if want_html_online:
            _log("正在生成 X岛风格 HTML (在线图)...")
            h = HtmlExporter(
                raw_title, thread_id, thread_url,
                output_dir=html_dir, mode="online", index_href=index_href,
            )
            if po_hashes:
                h.set_po_hashes(po_hashes)
            h.set_main_post(fin)
            for reply in replies:
                h.add_reply(reply)
            out = h.finish()
            generated.append(out)
            _log(f"HTML (在线) 已生成: {out}")

        if want_html_local:
            _log("正在生成 X岛风格 HTML (本地图，并发下载配图)...")
            suffix = "_local" if both_html else ""
            h = HtmlExporter(
                raw_title, thread_id, thread_url,
                output_dir=html_dir, mode="local", filename_suffix=suffix, index_href=index_href,
            )
            h.plugin(client.s)
            if po_hashes:
                h.set_po_hashes(po_hashes)
            h.set_main_post(fin)
            for reply in replies:
                h.add_reply(reply)
            def _html_img_progress(done, total, skipped, failed):
                step = 1 if total <= 10 else 5
                if done == 1 or done == total or done % step == 0:
                    _log(f"HTML 本地图进度 {done}/{total}（新下 {done - skipped - failed} / 跳过 {skipped} / 失败 {failed}）")
            out = h.finish(progress_cb=_html_img_progress)
            generated.append(out)
            _log(f"HTML (本地) 已生成: {out}")

        return generated

    def get_cache_status(self, raw_id: str, mode: str = "all", extra_po_hashes=None, cache_dir: str = ".log") -> dict:
        try:
            thread_id = parse_thread_id(raw_id)
        except Exception:
            return {"valid": False, "exists": False, "pages": 0, "replies": 0, "mode": mode}
        extra_hashes = parse_extra_po_hashes(extra_po_hashes)
        effective_mode = "all" if extra_hashes else ("po" if mode == "po" else "all")
        info = Xdnmb.get_cache_info(thread_id, mode=effective_mode, cache_dir=cache_dir)
        return {"valid": True, **info}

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
        build_index: bool = False,
        force_refresh: bool = False,
        output_dir: str = ".tmp",
        log_cb=None,
    ) -> dict:
        def _log(msg):
            if log_cb:
                log_cb(msg)

        thread_id = parse_thread_id(raw_id)
        client = Xdnmb(cookie)
        extra_hashes = parse_extra_po_hashes(extra_po_hashes)
        refresh_tip = "，强制全量重拉" if force_refresh else ""
        if extra_hashes:
            handler = client.all
            _log(
                f"拉取串 No.{thread_id}（模式：多 PO 过滤，拉取全串；额外饼干：{', '.join(extra_hashes)}{refresh_tip}）..."
            )
        else:
            handler = client.po if mode == "po" else client.all
            _log(f"拉取串 No.{thread_id}（模式：{'只看PO' if mode == 'po' else '所有回复'}{refresh_tip}）...")
        fin = client.get_with_cache(thread_id, handler, force_refresh=force_refresh)
        if custom_title:
            fin["title"] = custom_title
        fin["id"] = thread_id

        orig_count = len(fin.get("Replies", []))
        _log(f"获取完成：{orig_count} 条回复 | 标题：{fin.get('title')}")

        whitelist = []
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

        has_html = any(f in formats for f in ("html", "html_online", "html_local"))
        html_dir = os.path.join(output_dir, "html") if has_html else output_dir
        index_href = "../index.html" if (build_index and has_html) else ""
        files = self.export_thread(
            fin, thread_id, client, formats,
            md_path_type=md_path_type, output_dir=output_dir, html_output_dir=html_dir,
            po_hashes=whitelist, index_href=index_href, log_cb=log_cb,
        )
        index_info = None
        if build_index and has_html:
            index_info = rebuild_html_catalog(output_dir)
            _log(f"离线书架已更新：{index_info['index_path']}（共收录 {index_info['count']} 串）")
        return {
            "thread_id": thread_id,
            "title": fin.get("title"),
            "original_replies": orig_count,
            "kept_replies": len(fin.get("Replies", [])),
            "files": files,
            "index": index_info,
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
        build_index: bool = False,
        force_refresh: bool = False,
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
                fin = client.get_with_cache(tid, handler, force_refresh=force_refresh)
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
                has_html = any(f in formats for f in ("html", "html_online", "html_local"))
                idx_href = (
                    os.path.relpath(os.path.join(output_root, "index.html"), thread_dir).replace("\\", "/")
                    if (build_index and has_html) else ""
                )
                self.export_thread(
                    fin, tid, client, formats,
                    md_path_type=md_path_type, output_dir=thread_dir, index_href=idx_href, log_cb=log_cb,
                )
                success += 1
                _log(f"[{idx}/{total}] No.{tid} 下载成功")
            except Exception as e:
                failed.append({"id": tid, "error": str(e)})
                _log(f"[{idx}/{total}] No.{tid} 失败: {e}")

        index_info = None
        if build_index and any(f in formats for f in ("html", "html_online", "html_local")):
            index_info = rebuild_html_catalog(output_root)
            _log(f"离线书架已更新：{index_info['index_path']}（共收录 {index_info['count']} 串）")

        if progress_cb:
            progress_cb(total, total, f"批量下载完成：成功 {success}，失败 {len(failed)}")

        return {
            "output_dir": batch_dir,
            "total": total,
            "success": success,
            "failed": failed,
            "index": index_info,
        }

    def rebuild_archive_index(self, root_dir: str = ".tmp") -> dict:
        return rebuild_html_catalog(root_dir)

    @staticmethod
    def _safe_archive_path(root_dir: str, rel_path: str) -> str:
        abs_root = os.path.abspath(root_dir)
        norm = str(rel_path or "").replace("\\", "/").lstrip("/")
        if not norm:
            raise ValueError("无效的文件路径")
        target = os.path.abspath(os.path.join(abs_root, norm))
        if os.path.commonpath([abs_root, target]) != abs_root:
            raise ValueError(f"非法路径（越界访问）: {rel_path}")
        return target

    def list_archive_shelf(self, root_dir: str = ".tmp") -> dict:
        info = rebuild_html_catalog(root_dir)
        abs_root = os.path.abspath(root_dir)
        html_root = os.path.join(abs_root, "html")
        categories = ["单串归档"]
        seen = set(categories)
        if os.path.isdir(html_root):
            for entry in sorted(os.listdir(html_root)):
                full = os.path.join(html_root, entry)
                if os.path.isdir(full) and not entry.endswith("_files") and not entry.startswith("."):
                    if entry not in seen:
                        categories.append(entry)
                        seen.add(entry)
        for item in info["items"]:
            grp = item.get("group") or "单串归档"
            if grp not in seen:
                categories.append(grp)
                seen.add(grp)
        return {
            "index_path": info["index_path"],
            "count": info["count"],
            "categories": categories,
            "items": info["items"],
        }

    def create_archive_category(self, name: str, root_dir: str = ".tmp") -> dict:
        raw = str(name or "").strip()
        if not raw:
            raise ValueError("分类名称不能为空")
        clean = sanitize_folder_name(raw, max_length=60)
        if clean in ("单串归档", "html", "未命名") or clean.endswith("_files") or clean.startswith("."):
            raise ValueError(f"不支持使用保留名称作为分类: {raw}")
        target_dir = os.path.join(os.path.abspath(root_dir), "html", clean)
        mkdir(target_dir)
        shelf = self.list_archive_shelf(root_dir)
        return {"category": clean, "shelf": shelf}

    @staticmethod
    def _rewrite_moved_html(dst_file: str, old_stem: str, new_stem: str, new_back_href: str):
        """搬家后校正 HTML 内部 *_files 本地图引用（撞名改名时）与返回书架相对路径，保留原 mtime"""
        try:
            st = os.stat(dst_file)
            with open(dst_file, "r", encoding="utf-8") as f:
                doc = f.read()
            updated = doc
            if old_stem != new_stem:
                old_dir_raw = f"{old_stem}_files"
                new_dir_enc = url_quote(f"{new_stem}_files")
                old_dir_enc = url_quote(old_dir_raw)
                updated = updated.replace(f"./{old_dir_enc}/", f"./{new_dir_enc}/")
                if old_dir_raw != old_dir_enc:
                    updated = updated.replace(f"./{old_dir_raw}/", f"./{new_dir_enc}/")
            if new_back_href:
                esc_back = xml_escape(new_back_href)
                updated = re.sub(
                    r'(<a\s+id=["\']h-back-shelf["\']\s+href=["\'])([^"\']*)(["\'])',
                    lambda m: f"{m.group(1)}{esc_back}{m.group(3)}",
                    updated,
                    count=1,
                )
            if updated != doc:
                with open(dst_file, "w", encoding="utf-8") as f:
                    f.write(updated)
                os.utime(dst_file, (st.st_atime, st.st_mtime))
        except Exception:
            pass

    @staticmethod
    def _cleanup_empty_batch_dirs(start_dir: str, abs_root: str):
        """仅自动清理批量下载（订阅_*）搬空或删空后残留的空壳目录，保留用户在 html/ 下建的分类目录"""
        cur = os.path.abspath(start_dir)
        html_root = os.path.abspath(os.path.join(abs_root, "html"))
        while cur != abs_root and os.path.commonpath([abs_root, cur]) == abs_root:
            if cur == html_root or os.path.commonpath([html_root, cur]) == html_root:
                break
            rel = os.path.relpath(cur, abs_root).replace("\\", "/")
            top = rel.split("/", 1)[0]
            if not top.startswith("订阅_"):
                break
            try:
                if os.path.isdir(cur) and not os.listdir(cur):
                    os.rmdir(cur)
                else:
                    break
            except Exception:
                break
            cur = os.path.dirname(cur)

    def move_archive_items(self, rel_paths: list, target_category: str, root_dir: str = ".tmp") -> dict:
        abs_root = os.path.abspath(root_dir)
        cat = str(target_category or "").strip()
        if not cat or cat == "单串归档":
            dst_dir = os.path.join(abs_root, "html")
        else:
            clean = sanitize_folder_name(cat, max_length=60)
            if clean.endswith("_files") or clean.startswith("."):
                raise ValueError(f"非法目标分类: {cat}")
            dst_dir = os.path.join(abs_root, "html", clean)
        mkdir(dst_dir)

        moved, skipped, errors = 0, 0, []
        for rp in rel_paths or []:
            try:
                src_file = self._safe_archive_path(abs_root, rp)
                if not os.path.isfile(src_file) or not src_file.lower().endswith(".html"):
                    skipped += 1
                    continue
                src_dir = os.path.dirname(src_file)
                if os.path.abspath(src_dir) == os.path.abspath(dst_dir):
                    skipped += 1
                    continue

                fname = os.path.basename(src_file)
                stem, ext = os.path.splitext(fname)
                dst_stem = stem
                dst_file = os.path.join(dst_dir, fname)
                if os.path.exists(dst_file) or (
                    os.path.isdir(os.path.join(src_dir, f"{stem}_files"))
                    and os.path.exists(os.path.join(dst_dir, f"{stem}_files"))
                ):
                    n = 2
                    while (
                        os.path.exists(os.path.join(dst_dir, f"{stem}_{n}{ext}"))
                        or os.path.exists(os.path.join(dst_dir, f"{stem}_{n}_files"))
                    ):
                        n += 1
                    dst_stem = f"{stem}_{n}"
                    dst_file = os.path.join(dst_dir, f"{dst_stem}{ext}")

                # 若存在配套 *_files 本地图片目录，一并迁移
                src_assets = os.path.join(src_dir, f"{stem}_files")
                if os.path.isdir(src_assets):
                    dst_assets = os.path.join(dst_dir, f"{dst_stem}_files")
                    shutil.move(src_assets, dst_assets)
                shutil.move(src_file, dst_file)
                back_rel = os.path.relpath(os.path.join(abs_root, "index.html"), dst_dir).replace("\\", "/")
                self._rewrite_moved_html(dst_file, stem, dst_stem, back_rel)
                self._cleanup_empty_batch_dirs(src_dir, abs_root)
                moved += 1
            except Exception as e:
                errors.append({"path": rp, "error": str(e)})

        shelf = self.list_archive_shelf(root_dir)
        return {"moved": moved, "skipped": skipped, "errors": errors, "shelf": shelf}

    def delete_archive_items(self, rel_paths: list, root_dir: str = ".tmp") -> dict:
        abs_root = os.path.abspath(root_dir)
        deleted, errors = 0, []
        for rp in rel_paths or []:
            try:
                src_file = self._safe_archive_path(abs_root, rp)
                if not os.path.isfile(src_file) or not src_file.lower().endswith(".html"):
                    continue
                if os.path.abspath(src_file) == os.path.abspath(os.path.join(abs_root, "index.html")):
                    continue
                src_dir = os.path.dirname(src_file)
                stem = os.path.splitext(os.path.basename(src_file))[0]
                assets_dir = os.path.join(src_dir, f"{stem}_files")
                os.remove(src_file)
                if os.path.isdir(assets_dir):
                    shutil.rmtree(assets_dir, ignore_errors=True)
                self._cleanup_empty_batch_dirs(src_dir, abs_root)
                deleted += 1
            except Exception as e:
                errors.append({"path": rp, "error": str(e)})

        shelf = self.list_archive_shelf(root_dir)
        return {"deleted": deleted, "errors": errors, "shelf": shelf}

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
