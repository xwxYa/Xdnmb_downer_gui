import argparse
import asyncio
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
        q = queue.Queue(maxsize=200)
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
            dead = []
            for q in self.subscribers:
                try:
                    q.put_nowait(payload)
                except queue.Full:
                    dead.append(q)
            for q in dead:
                self.subscribers.remove(q)

    def log(self, message: str, channel: str = "single"):
        self.emit("log", {"channel": channel, "message": message})

    def request_manual_review(self, candidates: list) -> list:
        review_id = str(uuid_lib.uuid4())
        ev = threading.Event()
        holder = {"indices": []}
        with self.lock:
            self.pending_reviews[review_id] = (ev, holder)
        self.emit("review_request", {"review_id": review_id, "candidates": candidates})
        ev.wait()
        with self.lock:
            self.pending_reviews.pop(review_id, None)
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


# ==================== API 路由 ====================

@app.get("/")
def index():
    return FileResponse(os.path.join(WEB_DIR, "index.html"))


@app.get("/assets/icon.png")
def app_icon():
    return FileResponse(os.path.join(ASSETS_DIR, "icon.png"))


@app.get("/api/state")
def get_state():
    return {
        "cookie": service.get_saved_cookie(),
        "uuid": service.get_saved_uuid(),
        "words": ContentFilter.get_meaningless_words(),
        "busy": dict(hub.busy),
        "guides": {"cookie": COOKIE_GUIDE, "uuid": UUID_GUIDE},
    }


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
    out_dir = os.path.abspath(".tmp")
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
        info = service.rebuild_archive_index(".tmp")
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
        return {"ok": True, **service.list_archive_shelf(".tmp")}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/api/archive/category")
def create_archive_category(req: ArchiveCategoryReq):
    try:
        res = service.create_archive_category(req.name, ".tmp")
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
        res = service.move_archive_items(req.rel_paths, req.target_category, ".tmp")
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
        res = service.delete_archive_items(req.rel_paths, ".tmp")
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
                output_dir=".tmp",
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
                output_root=".tmp",
                log_cb=lambda m: hub.log(m, "single"),
                progress_cb=lambda cur, tot, msg: hub.emit(
                    "progress", {"task": "batch", "current": cur, "total": tot, "message": msg}
                ),
            )
            hub.emit("task_done", {"task": "batch", "ok": True, "result": res})
        except Exception as e:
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
    server.should_exit = True


def main():
    # 兼容 pythonw.exe / PyInstaller --windowed 无控制台模式（避免 uvicorn / print 访问 None 流崩溃）
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")

    # 双模入口：如果带有 CLI 子命令或 -c/--cookie，直接转交给 cli.py（打包后的单文件 exe 同样支持 CLI）
    cli_cmds = {"cookie", "dl", "sub", "words", "index"}
    if len(sys.argv) > 1 and (
        sys.argv[1] in cli_cmds
        or sys.argv[1] in ("-c", "--cookie")
        or any(arg in cli_cmds for arg in sys.argv[1:4])
    ):
        from cli import main as cli_main
        cli_main()
        return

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
