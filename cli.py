#!/usr/bin/env python3
"""
Xdnmb 简洁命令行工具
示例：
  python cli.py cookie set "PHPSESSID=xxx; userhash=yyy"
  python cli.py dl 51340998 -f txt,epub --po --filter auto,smart
  python cli.py sub list --uuid YOUR_UUID
  python cli.py sub dl --uuid YOUR_UUID --all -f md_local
  python cli.py sub migrate --from OLD_UUID --to NEW_UUID --all
"""
import argparse
import os
import sys

from src.api import Xdnmb
from src.filter import ContentFilter
from src.service import DownloadService


FORMAT_ALIAS = {
    "txt": "txt",
    "epub": "epub",
    "html": "html_online",
    "html_online": "html_online",
    "html_local": "html_local",
    "md": "md_online",
    "md_online": "md_online",
    "md_local": "md_local",
}


def parse_formats(raw: str) -> list:
    out = []
    for part in raw.split(","):
        key = part.strip().lower()
        if not key:
            continue
        if key not in FORMAT_ALIAS:
            raise ValueError(f"不支持的输出格式: {key}（可选: txt, epub, html, html_local, md, md_local）")
        mapped = FORMAT_ALIAS[key]
        if mapped not in out:
            out.append(mapped)
    return out or ["txt"]


def parse_filters(raw: str):
    parts = {p.strip().lower() for p in (raw or "").split(",") if p.strip()}
    return ("auto" in parts, "smart" in parts)


def ensure_cookie(svc: DownloadService, arg_cookie: str = "") -> str:
    cookie = (arg_cookie or svc.get_saved_cookie()).strip()
    if not cookie:
        print('[错误] 未配置 Cookie，请先执行: python cli.py cookie set "PHPSESSID=...; userhash=..."')
        sys.exit(1)
    return cookie


def cmd_cookie(args, svc: DownloadService):
    if args.action == "show":
        c = svc.get_saved_cookie()
        print(c if c else "(尚未保存 Cookie)")
    elif args.action == "set":
        raw_val = " ".join(args.value).strip() if isinstance(args.value, list) else str(args.value or "").strip()
        if not raw_val:
            print("[错误] 请提供 Cookie 字符串")
            sys.exit(1)
        saved = svc.save_cookie(raw_val)
        print(f"[完成] Cookie 已保存: {saved}")


def cmd_dl(args, svc: DownloadService):
    cookie = ensure_cookie(svc, args.cookie)
    formats = parse_formats(args.format)
    f_auto, f_smart = parse_filters(args.filter)
    res = svc.download_single(
        cookie=cookie,
        raw_id=args.target,
        formats=formats,
        mode="po" if args.po else "all",
        custom_title=args.title or "",
        md_path_type="absolute" if args.abs else "relative",
        filter_auto=f_auto,
        filter_smart=f_smart,
        extra_po_hashes=args.extra_po,
        build_index=args.index,
        force_refresh=args.force,
        output_dir=args.out.strip() or svc.get_output_dir(),
        log_cb=print,
    )
    print(f"[完成] No.{res['thread_id']}《{res['title']}》保留 {res['kept_replies']}/{res['original_replies']} 条回复")
    for path in res["files"]:
        print(f"  -> {path}")


def cmd_sub(args, svc: DownloadService):
    cookie = ensure_cookie(svc, args.cookie)
    client = Xdnmb(cookie)

    if args.sub_cmd == "list":
        uuid = (args.uuid or svc.get_saved_uuid()).strip()
        if not uuid:
            print("[错误] 请通过 --uuid 指定订阅 UUID")
            sys.exit(1)
        svc.save_uuid(uuid)
        items = client.get_subscribe_list(uuid, use_cache=False)
        print(f"共获取 {len(items)} 条订阅：")
        for it in items:
            preview = it["content_preview"][:45].replace("\n", " ")
            print(f"  No.{it['id']:<10} | {it['title'][:18]:<18} | {preview}")

    elif args.sub_cmd == "dl":
        uuid = (args.uuid or svc.get_saved_uuid()).strip()
        if not uuid:
            print("[错误] 请通过 --uuid 指定订阅 UUID")
            sys.exit(1)
        svc.save_uuid(uuid)
        items = client.get_subscribe_list(uuid, use_cache=False)
        if args.ids:
            wanted = {int(x.strip()) for x in args.ids.split(",") if x.strip()}
            selected = [it for it in items if int(it["id"]) in wanted]
        elif args.all:
            selected = items
        else:
            print("[错误] 请指定 --all 或 --ids 123,456")
            sys.exit(1)

        if not selected:
            print("[提示] 没有匹配的订阅串")
            return

        formats = parse_formats(args.format)
        f_auto, f_smart = parse_filters(args.filter)
        res = svc.download_batch(
            cookie=cookie,
            threads=selected,
            formats=formats,
            mode="po" if args.po else "all",
            md_path_type="absolute" if args.abs else "relative",
            filter_auto=f_auto,
            filter_smart=f_smart,
            build_index=args.index,
            force_refresh=args.force,
            output_root=args.out.strip() or svc.get_output_dir(),
            log_cb=print,
        )
        print(f"[完成] 成功 {res['success']}/{res['total']}，失败 {len(res['failed'])}，目录：{res['output_dir']}")

    elif args.sub_cmd == "migrate":
        items = client.get_subscribe_list(args.src.strip(), use_cache=False)
        if args.ids:
            ids = [int(x.strip()) for x in args.ids.split(",") if x.strip()]
        elif args.all:
            ids = [int(it["id"]) for it in items]
        else:
            print("[错误] 请指定 --all 或 --ids 123,456")
            sys.exit(1)

        res = svc.migrate_subscriptions(
            cookie=cookie,
            target_uuid=args.dst.strip(),
            thread_ids=ids,
            log_cb=print,
        )
        print(f"[完成] 成功 {res['success']}，跳过 {res['skipped']}，失败 {len(res['failed'])}")


def cmd_words(args, _svc: DownloadService):
    words = ContentFilter.get_meaningless_words()
    if args.action == "list":
        print(f"当前共 {len(words)} 个无意义过滤词：\n  " + ", ".join(words))
    elif args.action == "add":
        if args.word and args.word not in words:
            words.append(args.word)
            ContentFilter.save_words(words)
        print(f"[完成] 已添加: {args.word}")
    elif args.action == "rm":
        words = [w for w in words if w != args.word]
        ContentFilter.save_words(words)
        print(f"[完成] 已移除: {args.word}")
    elif args.action == "reset":
        ContentFilter.reset_words()
        print("[完成] 词汇表已恢复默认")


def cmd_output(args, svc: DownloadService):
    if args.action == "show":
        cur = svc.get_output_dir()
        print(f"当前默认输出与书架根目录: {cur} ({os.path.abspath(cur)})")
    elif args.action == "set":
        if not args.path.strip():
            print("[错误] 请提供目标目录路径，例如: xdnmb output set \"D:\\XdnmbArchive\"")
            sys.exit(1)
        saved = svc.save_output_dir(args.path)
        print(f"[完成] 默认输出与书架根目录已更新为: {saved} ({os.path.abspath(saved)})")
    elif args.action == "reset":
        saved = svc.save_output_dir(".tmp")
        print(f"[完成] 已恢复默认输出目录: {saved} ({os.path.abspath(saved)})")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="xdnmb", description="Xdnmb 简洁命令行下载器")
    p.add_argument("-c", "--cookie", default="", help="临时指定 Cookie（默认读取已保存配置）")
    sub = p.add_subparsers(dest="cmd", required=True)

    pc = sub.add_parser("cookie", help="查看或保存 Cookie")
    pc.add_argument("action", choices=["show", "set"])
    pc.add_argument("value", nargs="*", default=[])

    pd = sub.add_parser("dl", help="下载单个串")
    pd.add_argument("target", help="串 ID 或完整网址")
    pd.add_argument("-f", "--format", default="txt", help="导出格式，逗号分隔: txt,epub,html,html_local,md,md_local")
    pd.add_argument("--po", action="store_true", help="只下载 PO 的回复")
    pd.add_argument("--extra-po", default="", help="额外 PO 饼干（逗号/空格分隔），填写后自动拉取全串按多 PO 白名单过滤")
    pd.add_argument("--index", action="store_true", help="导出 HTML 后自动更新离线书架首页 (index.html)")
    pd.add_argument("--force", action="store_true", help="忽略本地分页缓存，强制从第 1 页全量重拉")
    pd.add_argument("-t", "--title", default="", help="自定义标题")
    pd.add_argument("--filter", default="", help="内容过滤，逗号分隔: auto,smart")
    pd.add_argument("--abs", action="store_true", help="Markdown 本地图使用绝对路径")
    pd.add_argument("-o", "--out", default="", help="输出目录（默认读取已配置的 output_dir，未配置时为 .tmp）")

    ps = sub.add_parser("sub", help="订阅列表、批量下载与迁移")
    ps_sub = ps.add_subparsers(dest="sub_cmd", required=True)

    ps_list = ps_sub.add_parser("list", help="列出订阅串")
    ps_list.add_argument("--uuid", default="", help="订阅 UUID（默认读取上次保存）")

    ps_dl = ps_sub.add_parser("dl", help="批量下载订阅串")
    ps_dl.add_argument("--uuid", default="", help="订阅 UUID")
    ps_dl.add_argument("--all", action="store_true", help="下载全部订阅串")
    ps_dl.add_argument("--ids", default="", help="指定串 ID，逗号分隔")
    ps_dl.add_argument("-f", "--format", default="txt", help="导出格式: txt,epub,html,html_local,md,md_local")
    ps_dl.add_argument("--po", action="store_true", help="只下载 PO 回复")
    ps_dl.add_argument("--index", action="store_true", help="导出 HTML 后自动更新离线书架首页 (index.html)")
    ps_dl.add_argument("--force", action="store_true", help="忽略本地分页缓存，强制从第 1 页全量重拉")
    ps_dl.add_argument("--filter", default="", help="内容过滤: auto,smart")
    ps_dl.add_argument("--abs", action="store_true", help="Markdown 本地图使用绝对路径")
    ps_dl.add_argument("-o", "--out", default="", help="输出根目录（默认读取已配置的 output_dir，未配置时为 .tmp）")

    ps_mig = ps_sub.add_parser("migrate", help="迁移订阅到新 UUID（自动去重）")
    ps_mig.add_argument("--from", dest="src", required=True, help="源 UUID")
    ps_mig.add_argument("--to", dest="dst", required=True, help="目标 UUID")
    ps_mig.add_argument("--all", action="store_true", help="迁移全部")
    ps_mig.add_argument("--ids", default="", help="指定串 ID，逗号分隔")

    pw = sub.add_parser("words", help="管理无意义过滤词汇表")
    pw.add_argument("action", choices=["list", "add", "rm", "reset"])
    pw.add_argument("word", nargs="?", default="")

    pi = sub.add_parser("index", help="扫描并重建离线 X岛 书架首页 (index.html)")
    pi.add_argument("-o", "--out", default="", help="归档根目录（默认读取已配置的 output_dir，未配置时为 .tmp）")

    po = sub.add_parser("output", help="查看、设置或重置默认输出与书架根目录（与 GUI 共享）")
    po.add_argument("action", choices=["show", "set", "reset"])
    po.add_argument("path", nargs="?", default="")

    return p


def _ensure_safe_stdio():
    for name in ("stdout", "stderr"):
        stream = getattr(sys, name, None)
        if stream is None or not hasattr(stream, "reconfigure"):
            continue
        enc = (getattr(stream, "encoding", "") or "").lower().replace("_", "-")
        try:
            is_tty = bool(stream.isatty())
        except Exception:
            is_tty = False
        try:
            if is_tty or enc in ("utf-8", "utf8", "gbk", "cp936", "gb18030", "gb2312"):
                stream.reconfigure(errors="replace")
            else:
                stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            try:
                stream.reconfigure(errors="replace")
            except Exception:
                pass


def main():
    _ensure_safe_stdio()
    parser = build_parser()
    args = parser.parse_args()
    svc = DownloadService()
    try:
        if args.cmd == "cookie":
            cmd_cookie(args, svc)
        elif args.cmd == "dl":
            cmd_dl(args, svc)
        elif args.cmd == "sub":
            cmd_sub(args, svc)
        elif args.cmd == "words":
            cmd_words(args, svc)
        elif args.cmd == "index":
            root_dir = args.out.strip() or svc.get_output_dir()
            info = svc.rebuild_archive_index(root_dir)
            print(f"[完成] 离线书架已重建（共 {info['count']} 串）-> {info['index_path']}")
        elif args.cmd == "output":
            cmd_output(args, svc)
    except Exception as e:
        print(f"[错误] {e}")
        sys.exit(1)


if __name__ == "__main__":
    main()
