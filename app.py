import argparse
import asyncio
import atexit
import datetime
import json
import os
import queue
import socket
import subprocess
import sys
import threading
import time
import uuid as uuid_lib
import webbrowser
from typing import List

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
import uvicorn

from src.api import Xdnmb
from src.exporter import mkdir
from src.filter import ContentFilter
from src.guide import COOKIE_GUIDE, UUID_GUIDE
from src.service import DownloadService

# 兼容源码运行与 PyInstaller 单文件打包 (_MEIPASS)
BASE_DIR = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
WEB_DIR = os.path.join(BASE_DIR, "web")
ASSETS_DIR = os.path.join(BASE_DIR, "assets")

app = FastAPI(title="Xdnmb Downloader")
service = DownloadService()


class TaskHub:
    """管理后台任务锁、SSE 事件广播与手动审核同步"""

    def __init__(self):
        self.lock = threading.Lock()
        self.busy = {"single": False, "batch": False, "migrate": False}
        self.subscribers: List[queue.Queue] = []
        self.pending_reviews = {}

    def subscribe(self) -> queue.Queue:
        q = queue.Queue(maxsize=1000)
        with self.lock:
            self.subscribers.append(q)
        return q

    def unsubscribe(self, q: queue.Queue):
        with self.lock:
            if q in self.subscribers:
                self.subscribers.remove(q)

    def emit(self, event_type: str, data: dict):
        payload = {
            "type": event_type,
            "ts": datetime.datetime.now().strftime("%H:%M:%S"),
            **data,
        }
        with self.lock:
            for q in list(self.subscribers):
                try:
                    q.put_nowait(payload)
                except queue.Full:
                    # 队满时不踢掉订阅者：丢弃最旧一条为新事件腾位，保活控制消息与连接
                    try:
                        q.get_nowait()
                        q.put_nowait(payload)
                    except Exception:
                        pass

    def log(self, message: str, channel: str = "single"):
        self.emit("log", {"channel": channel, "message": message})

    def get_active_review(self):
        with self.lock:
            for rid, (_, holder) in self.pending_reviews.items():
                return {"review_id": rid, "candidates": holder.get("candidates", [])}
        return None

    def cancel_pending_reviews(self):
        with self.lock:
            items = list(self.pending_reviews.values())
            self.pending_reviews.clear()
        for ev, _ in items:
            ev.set()

    def request_manual_review(self, candidates: list, timeout_s: float = 600.0) -> list:
        with self.lock:
            has_client = len(self.subscribers) > 0
        if not has_client:
            self.log("未检测到前端连接，已自动跳过手动审核并保留候选回复")
            return []

        review_id = str(uuid_lib.uuid4())
        ev = threading.Event()
        holder = {"indices": [], "candidates": candidates}
        with self.lock:
            self.pending_reviews[review_id] = (ev, holder)
        self.emit("review_request", {"review_id": review_id, "candidates": candidates})
        finished = ev.wait(timeout=timeout_s)
        with self.lock:
            self.pending_reviews.pop(review_id, None)
        if not finished:
            self.log("手动审核等待超时，已保留剩余回复并继续导出")
            return []
        return holder["indices"]

    def submit_manual_review(self, review_id: str, delete_indices: list) -> bool:
        with self.lock:
            pair = self.pending_reviews.get(review_id)
        if not pair:
            return False
        ev, holder = pair
        holder["indices"] = [int(i) for i in delete_indices]
        ev.set()
        return True


hub = TaskHub()


# ==================== 请求模型 ====================

class CookieReq(BaseModel):
    cookie: str


class WordsReq(BaseModel):
    words: List[str]


class SingleDownloadReq(BaseModel):
    cookie: str
    thread_id: str
    custom_title: str = ""
    extra_po: str = ""
    formats: List[str]
    mode: str = "all"
    md_path_type: str = "relative"
    filter_auto: bool = False
    filter_smart: bool = False
    filter_manual: bool = False
    build_index: bool = False
    force_refresh: bool = False


class SubFetchReq(BaseModel):
    cookie: str
    uuid: str
    save_uuid: bool = True


class BatchDownloadReq(BaseModel):
    cookie: str
    threads: List[dict]
    formats: List[str]
    mode: str = "all"
    md_path_type: str = "relative"
    filter_auto: bool = False
    filter_smart: bool = False
    filter_manual: bool = False
    build_index: bool = False
    force_refresh: bool = False


class MigrateReq(BaseModel):
    cookie: str
    source_uuid: str
    target_uuid: str
    thread_ids: List[int]


class ReviewSubmitReq(BaseModel):
    review_id: str
    delete_indices: List[int]


class ArchiveCategoryReq(BaseModel):
    name: str


class ArchiveMoveReq(BaseModel):
    rel_paths: List[str]
    target_category: str = "单串归档"


class ArchiveDeleteReq(BaseModel):
    rel_paths: List[str]


class OutputDirReq(BaseModel):
    output_dir: str = ".tmp"


# ==================== API 路由 ====================

@app.get("/")
def index():
    return FileResponse(os.path.join(WEB_DIR, "index.html"))


@app.get("/assets/icon.png")
def app_icon():
    return FileResponse(os.path.join(ASSETS_DIR, "icon.png"))


@app.get("/api/state")
def get_state():
    out_dir = service.get_output_dir()
    return {
        "cookie": service.get_saved_cookie(),
        "uuid": service.get_saved_uuid(),
        "output_dir": out_dir,
        "output_dir_abs": os.path.abspath(out_dir),
        "words": ContentFilter.get_meaningless_words(),
        "busy": dict(hub.busy),
        "pending_review": hub.get_active_review(),
        "guides": {"cookie": COOKIE_GUIDE, "uuid": UUID_GUIDE},
    }


@app.post("/api/output-dir")
def save_output_dir(req: OutputDirReq):
    try:
        saved = service.save_output_dir(req.output_dir)
        abs_path = os.path.abspath(saved)
        hub.log(f"输出与书架根目录已更新为：{abs_path}")
        return {"ok": True, "output_dir": saved, "output_dir_abs": abs_path}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.get("/api/cache-status")
def get_cache_status(thread_id: str = "", mode: str = "all", extra_po: str = ""):
    if not thread_id.strip():
        return {"valid": False, "exists": False, "pages": 0, "replies": 0, "mode": mode}
    return service.get_cache_status(thread_id, mode=mode, extra_po_hashes=extra_po)


@app.post("/api/cookie")
def save_cookie(req: CookieReq):
    try:
        saved = service.save_cookie(req.cookie)
        hub.log("Cookie 已保存")
        return {"ok": True, "cookie": saved}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.get("/api/words")
def get_words():
    return {"words": ContentFilter.get_meaningless_words()}


@app.post("/api/words")
def save_words(req: WordsReq):
    saved = ContentFilter.save_words(req.words)
    hub.log(f"词汇表已保存，共 {len(saved)} 个词汇")
    return {"ok": True, "words": saved}


@app.post("/api/words/reset")
def reset_words():
    saved = ContentFilter.reset_words()
    hub.log("词汇表已恢复默认")
    return {"ok": True, "words": saved}


@app.post("/api/open-output")
def open_output():
    out_dir = os.path.abspath(service.get_output_dir())
    mkdir(out_dir)
    try:
        if sys.platform == "win32":
            os.startfile(out_dir)
        elif sys.platform == "darwin":
            subprocess.Popen(["open", out_dir])
        else:
            subprocess.Popen(["xdg-open", out_dir])
        return {"ok": True, "path": out_dir}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/api/open-archive")
def open_archive_index():
    try:
        out_root = service.get_output_dir()
        info = service.rebuild_archive_index(out_root)
        index_path = info["index_path"]
        hub.log(f"离线书架已刷新（共 {info['count']} 串）：{index_path}")
        if sys.platform == "win32":
            os.startfile(index_path)
        elif sys.platform == "darwin":
            subprocess.Popen(["open", index_path])
        else:
            subprocess.Popen(["xdg-open", index_path])
        return {"ok": True, **info}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/api/archive/list")
def list_archive():
    try:
        out_root = service.get_output_dir()
        return {"ok": True, "output_dir": out_root, "output_dir_abs": os.path.abspath(out_root), **service.list_archive_shelf(out_root)}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/api/archive/category")
def create_archive_category(req: ArchiveCategoryReq):
    try:
        res = service.create_archive_category(req.name, service.get_output_dir())
        hub.log(f"新建书架分类：{res['category']}")
        return {"ok": True, **res}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/api/archive/move")
def move_archive_items(req: ArchiveMoveReq):
    if not req.rel_paths:
        raise HTTPException(status_code=400, detail="请先勾选要移动的串")
    try:
        res = service.move_archive_items(req.rel_paths, req.target_category, service.get_output_dir())
        hub.log(f"书架迁移：已移动 {res['moved']} 串到「{req.target_category or '单串归档'}」")
        return {"ok": True, **res}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/api/archive/delete")
def delete_archive_items(req: ArchiveDeleteReq):
    if not req.rel_paths:
        raise HTTPException(status_code=400, detail="请先勾选要删除的串")
    try:
        res = service.delete_archive_items(req.rel_paths, service.get_output_dir())
        hub.log(f"书架清理：已删除 {res['deleted']} 串")
        return {"ok": True, **res}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/api/subscriptions")
def fetch_subscriptions(req: SubFetchReq):
    if not req.cookie.strip():
        raise HTTPException(status_code=400, detail="请先设置 Cookie")
    if not req.uuid.strip():
        raise HTTPException(status_code=400, detail="请输入订阅 UUID")
    if req.save_uuid:
        service.save_uuid(req.uuid)
    try:
        client = Xdnmb(req.cookie)
        items = client.get_subscribe_list(req.uuid.strip(), use_cache=False)
        hub.log(f"已获取 {len(items)} 个订阅串")
        return {"ok": True, "items": items}
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/api/download/single")
def start_single_download(req: SingleDownloadReq):
    if not req.cookie.strip():
        raise HTTPException(status_code=400, detail="请先在顶部设置 Cookie")
    if not req.formats:
        raise HTTPException(status_code=400, detail="请至少选择一种输出格式")

    with hub.lock:
        if hub.busy["single"]:
            raise HTTPException(status_code=409, detail="单串下载正在进行中")
        hub.busy["single"] = True

    def worker():
        hub.emit("task_state", {"task": "single", "running": True})
        try:
            reviewer = hub.request_manual_review if req.filter_manual else None
            res = service.download_single(
                cookie=req.cookie,
                raw_id=req.thread_id,
                formats=req.formats,
                mode=req.mode,
                custom_title=req.custom_title.strip(),
                md_path_type=req.md_path_type,
                filter_auto=req.filter_auto,
                filter_smart=req.filter_smart,
                manual_reviewer=reviewer,
                extra_po_hashes=req.extra_po,
                build_index=req.build_index,
                force_refresh=req.force_refresh,
                output_dir=service.get_output_dir(),
                log_cb=lambda m: hub.log(m, "single"),
            )
            hub.emit("task_done", {"task": "single", "ok": True, "result": res})
        except Exception as e:
            hub.log(f"下载失败: {e}", "single")
            hub.emit("task_done", {"task": "single", "ok": False, "error": str(e)})
        finally:
            with hub.lock:
                hub.busy["single"] = False
            hub.emit("task_state", {"task": "single", "running": False})

    threading.Thread(target=worker, daemon=True).start()
    return {"ok": True}


@app.post("/api/download/batch")
def start_batch_download(req: BatchDownloadReq):
    if not req.cookie.strip():
        raise HTTPException(status_code=400, detail="请先在顶部设置 Cookie")
    if not req.threads:
        raise HTTPException(status_code=400, detail="请至少选择一个订阅串")
    if not req.formats:
        raise HTTPException(status_code=400, detail="请至少选择一种输出格式")

    with hub.lock:
        if hub.busy["batch"]:
            raise HTTPException(status_code=409, detail="批量下载正在进行中")
        hub.busy["batch"] = True

    def worker():
        hub.emit("task_state", {"task": "batch", "running": True})
        try:
            reviewer = hub.request_manual_review if req.filter_manual else None
            res = service.download_batch(
                cookie=req.cookie,
                threads=req.threads,
                formats=req.formats,
                mode=req.mode,
                md_path_type=req.md_path_type,
                filter_auto=req.filter_auto,
                filter_smart=req.filter_smart,
                manual_reviewer=reviewer,
                build_index=req.build_index,
                force_refresh=req.force_refresh,
                output_root=service.get_output_dir(),
                log_cb=lambda m: hub.log(m, "single"),
                progress_cb=lambda cur, tot, msg: hub.emit(
                    "progress", {"task": "batch", "current": cur, "total": tot, "message": msg}
                ),
            )
            hub.emit("task_done", {"task": "batch", "ok": True, "result": res})
        except Exception as e:
            hub.log(f"批量下载失败: {e}", "single")
            hub.emit("task_done", {"task": "batch", "ok": False, "error": str(e)})
        finally:
            with hub.lock:
                hub.busy["batch"] = False
            hub.emit("task_state", {"task": "batch", "running": False})

    threading.Thread(target=worker, daemon=True).start()
    return {"ok": True}


@app.post("/api/migrate")
def start_migrate(req: MigrateReq):
    if not req.cookie.strip():
        raise HTTPException(status_code=400, detail="请先在顶部设置 Cookie")
    if not req.source_uuid.strip() or not req.target_uuid.strip():
        raise HTTPException(status_code=400, detail="请输入源 UUID 与目标 UUID")
    if req.source_uuid.strip() == req.target_uuid.strip():
        raise HTTPException(status_code=400, detail="源 UUID 和目标 UUID 不能相同")
    if not req.thread_ids:
        raise HTTPException(status_code=400, detail="请至少选择一个要迁移的串")

    with hub.lock:
        if hub.busy["migrate"]:
            raise HTTPException(status_code=409, detail="订阅迁移正在进行中")
        hub.busy["migrate"] = True

    def worker():
        hub.emit("task_state", {"task": "migrate", "running": True})
        try:
            res = service.migrate_subscriptions(
                cookie=req.cookie,
                target_uuid=req.target_uuid.strip(),
                thread_ids=req.thread_ids,
                log_cb=lambda m: hub.log(m, "single"),
                progress_cb=lambda cur, tot, msg: hub.emit(
                    "progress", {"task": "migrate", "current": cur, "total": tot, "message": msg}
                ),
            )
            hub.emit("task_done", {"task": "migrate", "ok": True, "result": res})
        except Exception as e:
            hub.log(f"订阅迁移失败: {e}", "single")
            hub.emit("task_done", {"task": "migrate", "ok": False, "error": str(e)})
        finally:
            with hub.lock:
                hub.busy["migrate"] = False
            hub.emit("task_state", {"task": "migrate", "running": False})

    threading.Thread(target=worker, daemon=True).start()
    return {"ok": True}


@app.post("/api/review/submit")
def submit_review(req: ReviewSubmitReq):
    return {"ok": hub.submit_manual_review(req.review_id, req.delete_indices)}


@app.get("/api/events")
async def sse_events():
    q = hub.subscribe()

    async def gen():
        try:
            yield f"data: {json.dumps({'type': 'connected'}, ensure_ascii=False)}\n\n"
            while True:
                try:
                    item = q.get_nowait()
                    yield f"data: {json.dumps(item, ensure_ascii=False)}\n\n"
                except queue.Empty:
                    await asyncio.sleep(0.15)
        finally:
            hub.unsubscribe(q)

    return StreamingResponse(gen(), media_type="text/event-stream")


app.mount("/static", StaticFiles(directory=WEB_DIR), name="static")


# ==================== 轻量原生 WebView2 桌面壳 ====================

def find_free_port(preferred: int = 0) -> int:
    if preferred:
        return preferred
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def wait_port_ready(port: int, timeout_s: float = 5.0):
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                return True
        except OSError:
            time.sleep(0.05)
    return False


class WindowApi:
    """暴露给前端的零延迟窗口控制接口（窗口句柄存为私有 _window，避免被 pywebview 反射递归扫描）"""

    def __init__(self):
        self._window = None
        self._maximized = False

    def minimize(self):
        if self._window:
            self._window.minimize()

    def toggle_maximize(self):
        if not self._window:
            return
        if self._maximized:
            self._window.restore()
            self._maximized = False
        else:
            self._window.maximize()
            self._maximized = True

    def close(self):
        if self._window:
            self._window.destroy()

    def open_external(self, url: str):
        webbrowser.open(url)

    def choose_output_dir(self):
        if not self._window:
            return ""
        try:
            import webview
            dialog_type = getattr(getattr(webview, "FileDialog", None), "FOLDER", None)
            if dialog_type is None:
                dialog_type = getattr(webview, "FOLDER_DIALOG", 20)
            init_dir = os.path.abspath(service.get_output_dir())
            if not os.path.isdir(init_dir):
                init_dir = os.getcwd()
            chosen = self._window.create_file_dialog(dialog_type, directory=init_dir)
            if isinstance(chosen, (list, tuple)) and chosen:
                return str(chosen[0])
            if isinstance(chosen, str):
                return chosen
        except Exception:
            return ""
        return ""


def run_webview_shell(url: str, server: uvicorn.Server):
    import webview

    api_bridge = WindowApi()
    win = webview.create_window(
        title="Xdnmb 下载器",
        url=url,
        js_api=api_bridge,
        width=1160,
        height=800,
        min_size=(940, 660),
        frameless=True,
        easy_drag=False,
        resizable=True,
        background_color="#F5F4ED",
    )
    api_bridge._window = win
    icon_path = os.path.join(ASSETS_DIR, "icon.ico")
    if os.path.exists(icon_path):
        webview.start(private_mode=True, icon=icon_path)
    else:
        webview.start(private_mode=True)
    hub.cancel_pending_reviews()
    server.should_exit = True


def _configure_safe_stream(stream_name: str):
    stream = getattr(sys, stream_name, None)
    if stream is None:
        setattr(sys, stream_name, open(os.devnull, "w", encoding="utf-8"))
        return
    if not hasattr(stream, "reconfigure"):
        return
    enc = (getattr(stream, "encoding", "") or "").lower().replace("_", "-")
    try:
        is_tty = bool(stream.isatty())
    except Exception:
        is_tty = False
    try:
        # 真实终端或本就支持全量简体中文的 UTF-8/GBK/GB18030 管道：保留原编码防简体 cmd 管道乱码，仅加 replace 防颜文字崩溃
        if is_tty or enc in ("utf-8", "utf8", "gbk", "cp936", "gb18030", "gb2312"):
            stream.reconfigure(errors="replace")
        else:
            # 繁体 cp950 / 英文 cp1252 / 日文 cp932 等装不下简体字的管道：切 UTF-8 防崩溃
            stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        try:
            stream.reconfigure(errors="replace")
        except Exception:
            pass


def _ensure_cli_console_streams():
    """在 Windows --windowed 单文件 EXE 下运行 CLI 子命令时，尝试附着父终端控制台并安全输出（退出还原代码页）"""
    if sys.platform == "win32" and (sys.stdout is None or sys.stderr is None):
        try:
            import ctypes
            k32 = ctypes.windll.kernel32
            if k32.AttachConsole(-1):
                try:
                    old_cp = k32.GetConsoleOutputCP()
                    if old_cp and old_cp != 65001:
                        k32.SetConsoleOutputCP(65001)
                        atexit.register(k32.SetConsoleOutputCP, old_cp)
                except Exception:
                    pass
                if sys.stdout is None:
                    sys.stdout = open("CONOUT$", "w", encoding="utf-8", errors="replace", buffering=1)
                if sys.stderr is None:
                    sys.stderr = open("CONOUT$", "w", encoding="utf-8", errors="replace", buffering=1)
        except Exception:
            pass
    _configure_safe_stream("stdout")
    _configure_safe_stream("stderr")


def main():
    # 双模入口：如果带有 CLI 子命令或 -c/--cookie，直接转交给 cli.py（打包后的单文件 exe 同样支持 CLI）
    cli_cmds = {"cookie", "dl", "sub", "words", "index", "output"}
    is_cli_mode = len(sys.argv) > 1 and (
        sys.argv[1] in cli_cmds
        or sys.argv[1] in ("-c", "--cookie")
        or any(arg in cli_cmds for arg in sys.argv[1:4])
    )
    if is_cli_mode:
        _ensure_cli_console_streams()
        from cli import main as cli_main
        cli_main()
        return

    # 兼容 pythonw.exe / PyInstaller --windowed 无控制台模式，并防繁体/英文系统代码页 (cp950/cp1252) print 崩溃
    _configure_safe_stream("stdout")
    _configure_safe_stream("stderr")

    parser = argparse.ArgumentParser(description="Xdnmb 下载器桌面端")
    parser.add_argument("--port", type=int, default=0, help="指定端口（默认自动分配空闲端口）")
    parser.add_argument("--browser", action="store_true", help="强制用系统默认浏览器打开")
    parser.add_argument("--no-browser", action="store_true", help="仅启动后端服务")
    args = parser.parse_args()

    port = find_free_port(args.port)
    url = f"http://127.0.0.1:{port}"
    print(f"Xdnmb GUI 已启动: {url}")

    # log_config=None 彻底避免无控制台模式下 uvicorn 默认日志初始化调用 isatty() 崩溃
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_config=None)
    server = uvicorn.Server(config)

    if args.no_browser:
        server.run()
        return

    if not args.browser:
        try:
            import webview  # noqa: F401
            threading.Thread(target=server.run, daemon=True).start()
            wait_port_ready(port)
            run_webview_shell(url, server)
            return
        except ImportError:
            print("[提示] 未安装 pywebview，将使用默认浏览器打开")

    threading.Thread(target=lambda: (time.sleep(0.5), webbrowser.open(url)), daemon=True).start()
    server.run()


if __name__ == "__main__":
    main()
