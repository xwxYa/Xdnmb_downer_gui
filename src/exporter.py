from concurrent.futures import ThreadPoolExecutor, as_completed
import datetime
from html import escape as xml_escape, unescape as html_unescape
import json
import mimetypes
import os
import re
import shutil
import sys
from urllib.parse import quote as url_quote
import zipfile
from .network import Network

PROJECT_ROOT = getattr(sys, "_MEIPASS", os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

WINDOWS_RESERVED_NAMES = {
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}


def mkdir(path):
    if not path:
        return
    if not os.path.exists(path):
        os.makedirs(path, exist_ok=True)


def sanitize_folder_name(text, max_length=100):
    if not text:
        return "未命名"
    clean_text = re.sub(r"<br\s*/?>", " ", str(text), flags=re.IGNORECASE)
    clean_text = re.sub(r"<[^>]+>", "", clean_text)
    clean_text = re.sub(r"[\x00-\x1f\x7f]", "", clean_text)
    clean_text = re.sub(r'[/\\:*?"<>|]', "_", clean_text)
    clean_text = clean_text.strip(". ")
    clean_text = re.sub(r"\s+", " ", clean_text)
    if len(clean_text) > max_length:
        clean_text = clean_text[:max_length].strip(". ")
    if not clean_text:
        clean_text = "未命名"
    if clean_text.upper() in WINDOWS_RESERVED_NAMES:
        clean_text = f"_{clean_text}"
    return clean_text


def _split_html_lines(text):
    """清洗 X岛 HTML（合并 <br />\\n、剥离 <font> 等标签、还原 &gt; 等实体）并按段落切分"""
    if not text:
        return []
    normalized = str(text).replace("\r\n", "\n").replace("\r", "\n")
    normalized = re.sub(r"<br\s*/?>\n?", "\n", normalized, flags=re.IGNORECASE)
    normalized = re.sub(r"<[^>]+>", "", normalized)
    normalized = html_unescape(normalized)
    return [line.strip() for line in normalized.split("\n") if line.strip()]


def _guess_image_mime(filename):
    ext = os.path.splitext(filename)[1].lower()
    mapping = {
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".png": "image/png",
        ".gif": "image/gif",
        ".webp": "image/webp",
        ".bmp": "image/bmp",
        ".svg": "image/svg+xml",
    }
    if ext in mapping:
        return mapping[ext]
    guessed, _ = mimetypes.guess_type(filename)
    return guessed or "image/jpeg"


def ZIP_single(root_path, dir_path, epub_name=None):
    dir_name = epub_name or os.path.basename(dir_path)
    zip_file_path = os.path.join(root_path, dir_name + ".epub")
    mimetype_path = os.path.join(dir_path, "mimetype")

    with zipfile.ZipFile(zip_file_path, "w") as zipf:
        if os.path.exists(mimetype_path):
            zipf.write(mimetype_path, arcname="mimetype", compress_type=zipfile.ZIP_STORED)
        for root, _, files in os.walk(dir_path):
            for file in files:
                file_path = os.path.join(root, file)
                arc_name = os.path.relpath(file_path, dir_path).replace("\\", "/")
                if arc_name == "mimetype":
                    continue
                zipf.write(file_path, arcname=arc_name, compress_type=zipfile.ZIP_DEFLATED)
    return zip_file_path


class Epub:
    def __init__(self, name, url, output_dir=".tmp", cleanup_build_dir=True) -> None:
        self.raw_name = str(name) if name else "未命名"
        self.name = sanitize_folder_name(self.raw_name)
        self.url = str(url)
        self.output_dir = output_dir
        self.cleanup_build_dir = cleanup_build_dir
        self.build_dir = os.path.join(self.output_dir, f".epub_build_{self.name}")
        self.has_cover_img = False
        self.s = None
        self.list = []
        self.id = 1
        self.pics = []
        self._pic_filenames = set()
        self._cover_spec = None
        self._chapters = []
        self.forder_init()

    def forder_init(self):
        mkdir(self.output_dir)
        if os.path.exists(self.build_dir):
            shutil.rmtree(self.build_dir, ignore_errors=True)
        mkdir(self.build_dir)
        mkdir(os.path.join(self.build_dir, "META-INF"))
        with open(os.path.join(self.build_dir, "META-INF", "container.xml"), "w", encoding="utf-8") as f:
            f.write('''<?xml version="1.0" encoding="UTF-8"?>
<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
    <rootfiles>
        <rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>
    </rootfiles>
</container>''')
        with open(os.path.join(self.build_dir, "mimetype"), "w", encoding="utf-8") as f:
            f.write("application/epub+zip")

        for sub in ("OEBPS", "OEBPS/Images", "OEBPS/Styles", "OEBPS/Text"):
            mkdir(os.path.join(self.build_dir, sub))

        cover_candidates = [
            os.path.join(PROJECT_ROOT, "assets", "cover.jpg"),
            os.path.join(os.getcwd(), "assets", "cover.jpg"),
            os.path.join(os.getcwd(), "cover.jpg"),
        ]
        for candidate in cover_candidates:
            if os.path.exists(candidate):
                shutil.copyfile(candidate, os.path.join(self.build_dir, "OEBPS", "Images", "cover.jpg"))
                self.has_cover_img = True
                break

    def plugin(self, Net: Network):
        self.s = Net

    def _image_filename_from_url(self, img_url: str) -> str:
        clean = str(img_url).split("?")[0]
        if "/image/" in clean:
            tail = clean.split("/image/", 1)[1].replace("/", "_")
        else:
            tail = clean.rsplit("/", 1)[-1]
        return sanitize_folder_name(tail, max_length=120)

    def _download_images_map(self, urls: list, progress_cb=None) -> dict:
        if not urls or self.s is None:
            return {}
        unique_urls = list(dict.fromkeys(u for u in urls if u))
        if not unique_urls:
            return {}

        def download_single(img_url):
            filename = self._image_filename_from_url(img_url)
            filepath = os.path.join(self.build_dir, "OEBPS", "Images", filename)
            if os.path.exists(filepath) and os.path.getsize(filepath) > 0:
                return img_url, filename, True
            try:
                r = self.s.get(img_url, timeout=30)
                if r.status_code == 200 and r.content:
                    with open(filepath, "wb") as f:
                        f.write(r.content)
                    return img_url, filename, True
            except Exception:
                return img_url, None, False
            return img_url, None, False

        url_map = {}
        total = len(unique_urls)
        done = failed = 0
        with ThreadPoolExecutor(max_workers=6) as executor:
            futures = [executor.submit(download_single, u) for u in unique_urls]
            for fut in as_completed(futures):
                img_url, filename, ok = fut.result()
                done += 1
                if ok and filename:
                    url_map[img_url] = filename
                    if filename not in self._pic_filenames:
                        self._pic_filenames.add(filename)
                        self.pics.append(filename)
                else:
                    failed += 1
                if progress_cb:
                    progress_cb(done, total, failed)
        return url_map

    def download(self, urls: list):
        url_map = self._download_images_map(urls)
        return [url_map[u] for u in (urls or []) if u in url_map]

    def cover(self, text, pics=None):
        self._cover_spec = {"text": text, "pics": list(pics or [])}

    def add_text(self, text, title, pics=None):
        self._chapters.append({
            "id": self.id,
            "text": text,
            "title": str(title) if title else "无标题",
            "pics": list(pics or []),
        })
        self.id += 1

    def _write_cover_file(self, url_map: dict):
        if self._cover_spec is None:
            return
        safe_name = xml_escape(self.raw_name)
        safe_url = xml_escape(self.url)
        cover_svg = ""
        if self.has_cover_img:
            cover_svg = '''<div style="text-align: center; padding: 0pt; margin: 0pt;">
<svg xmlns="http://www.w3.org/2000/svg" height="100%" preserveAspectRatio="xMidYMid meet" version="1.1" viewBox="0 0 179 248" width="100%" xmlns:xlink="http://www.w3.org/1999/xlink">
<image height="248" width="179" xlink:href="../Images/cover.jpg"></image>
</svg>
</div>'''

        with open(os.path.join(self.build_dir, "OEBPS", "Text", "cover.xhtml"), "w", encoding="utf-8") as f:
            f.write(f'''<?xml version="1.0" encoding="utf-8" standalone="no"?>
<!DOCTYPE html PUBLIC "-//W3C//DTD XHTML 1.1//EN"
  "http://www.w3.org/TR/xhtml11/DTD/xhtml11.dtd">
<html xmlns="http://www.w3.org/1999/xhtml">
<head><title>书籍封面</title></head>
<body>
{cover_svg}
<h1>{safe_name}</h1>
<h2>{safe_url}</h2>
<h3>简介:</h3>
''')
            for line in _split_html_lines(self._cover_spec["text"]):
                f.write(f"<p>　　{xml_escape(line)}</p>\n")
            for u in self._cover_spec["pics"]:
                filename = url_map.get(u)
                if filename:
                    f.write(f'<p>　　<img src="../Images/{xml_escape(filename)}" alt=""/></p>\n')
            f.write("</body>\n</html>\n")

        self.list.append({"id": "cover", "url": "Text/cover.xhtml", "title": "书籍封面"})

    def _write_chapter_file(self, ch: dict, url_map: dict):
        safe_title = xml_escape(ch["title"])
        chapter_filename = f"{ch['id']:06d}.xhtml"
        with open(os.path.join(self.build_dir, "OEBPS", "Text", chapter_filename), "w", encoding="utf-8") as f:
            f.write(f'''<?xml version="1.0" encoding="utf-8" standalone="no"?>
<!DOCTYPE html PUBLIC "-//W3C//DTD XHTML 1.1//EN"
"http://www.w3.org/TR/xhtml11/DTD/xhtml11.dtd">
<html xmlns="http://www.w3.org/1999/xhtml">
<head><title>{safe_title}</title></head>
<body>
<h3>{safe_title}</h3>\n''')
            for line in _split_html_lines(ch["text"]):
                f.write(f"<p>　　{xml_escape(line)}</p>\n")
            for u in ch["pics"]:
                filename = url_map.get(u)
                if filename:
                    f.write(f'<p>　　<img src="../Images/{xml_escape(filename)}" alt=""/></p>\n')
            f.write("</body></html>")

        self.list.append({
            "id": f"ch_{ch['id']:06d}",
            "url": f"Text/{chapter_filename}",
            "title": ch["title"],
        })

    def finish(self, progress_cb=None):
        all_urls = []
        if self._cover_spec:
            all_urls.extend(self._cover_spec["pics"])
        for ch in self._chapters:
            all_urls.extend(ch["pics"])
        url_map = self._download_images_map(all_urls, progress_cb=progress_cb)

        self.list = []
        self._write_cover_file(url_map)
        for ch in self._chapters:
            self._write_chapter_file(ch, url_map)

        safe_name = xml_escape(self.raw_name)
        safe_url = xml_escape(self.url)

        with open(os.path.join(self.build_dir, "OEBPS", "toc.ncx"), "w", encoding="utf-8") as f:
            f.write(f'''<?xml version="1.0" encoding="utf-8" standalone="no" ?>
<!DOCTYPE ncx PUBLIC "-//NISO//DTD ncx 2005-1//EN"
 "http://www.daisy.org/z3986/2005/ncx-2005-1.dtd">
<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1">
<head>
<meta content="{safe_url}" name="dtb:uid"/>
<meta content="2" name="dtb:depth"/>
<meta content="0" name="dtb:totalPageCount"/>
<meta content="0" name="dtb:maxPageNumber"/>
</head>
<docTitle><text>{safe_name}</text></docTitle>
<docAuthor><text>{safe_url}</text></docAuthor>
<navMap>\n''')
            for idx, item in enumerate(self.list, 1):
                f.write(
                    f'<navPoint id="{xml_escape(item["id"])}" playOrder="{idx}">'
                    f'<navLabel><text>{xml_escape(item["title"])}</text></navLabel>'
                    f'<content src="{xml_escape(item["url"])}" /></navPoint>\n'
                )
            f.write("</navMap>\n</ncx>\n")

        with open(os.path.join(self.build_dir, "OEBPS", "content.opf"), "w", encoding="utf-8") as f:
            f.write(f'''<?xml version="1.0" encoding="utf-8" standalone="yes"?>
<package xmlns="http://www.idpf.org/2007/opf" unique-identifier="BookId" version="2.0">
<metadata xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:opf="http://www.idpf.org/2007/opf">
<dc:identifier id="BookId">{safe_url}</dc:identifier>
<dc:title>{safe_name}</dc:title>
<dc:creator opf:role="aut">{safe_url}</dc:creator>
<dc:language>zh-CN</dc:language>
<dc:publisher></dc:publisher>
</metadata>
<manifest>
<item href="toc.ncx" id="ncx" media-type="application/x-dtbncx+xml" />
''')
            if self.has_cover_img:
                f.write('<item href="Images/cover.jpg" id="cover_img" media-type="image/jpeg" />\n')
            for item in self.list:
                f.write(
                    f'<item href="{xml_escape(item["url"])}" id="item_{xml_escape(item["id"])}" '
                    f'media-type="application/xhtml+xml" />\n'
                )
            for idx, filename in enumerate(self.pics, 1):
                f.write(
                    f'<item href="Images/{xml_escape(filename)}" id="img_{idx}" '
                    f'media-type="{_guess_image_mime(filename)}" />\n'
                )
            f.write('</manifest>\n<spine toc="ncx">\n')
            for item in self.list:
                f.write(f'<itemref idref="item_{xml_escape(item["id"])}" />\n')
            f.write(
                '</spine>\n<guide>\n<reference href="Text/cover.xhtml" title="书籍封面" type="cover" />\n</guide>\n</package>'
            )

        epub_path = ZIP_single(self.output_dir, self.build_dir, epub_name=self.name)
        if self.cleanup_build_dir:
            shutil.rmtree(self.build_dir, ignore_errors=True)
        return epub_path


class TXT:
    def __init__(self, name, output_dir=".tmp") -> None:
        mkdir(output_dir)
        self.name = sanitize_folder_name(name)
        self.filepath = os.path.join(output_dir, f"{self.name}.txt")
        self.f = open(self.filepath, "w", encoding="utf-8")

    def add(self, text):
        lines = _split_html_lines(text)
        if lines:
            self.f.write("\n\n".join(lines) + "\n")

    def finish(self):
        if hasattr(self, "f") and not self.f.closed:
            self.f.close()
        return self.filepath

    def __del__(self):
        if hasattr(self, "f") and not self.f.closed:
            self.f.close()


class Markdown:
    def __init__(self, name, url, mode="online", path_type="relative", output_dir=".tmp", filename_suffix="") -> None:
        mkdir(output_dir)
        self.raw_name = str(name) if name else "未命名"
        self.name = sanitize_folder_name(self.raw_name)
        self.file_stem = f"{self.name}{filename_suffix}"
        self.url = str(url)
        self.mode = mode
        self.path_type = path_type
        self.output_dir = output_dir
        self.s = None

        if mode == "local":
            self.img_folder_name = f"{self.file_stem}_files"
            self.img_dir = os.path.join(self.output_dir, self.img_folder_name)
            mkdir(os.path.join(self.img_dir, "images"))

        self.filepath = os.path.join(self.output_dir, f"{self.file_stem}.md")
        self.f = open(self.filepath, "w", encoding="utf-8")
        self._ended_with_hr = False
        self.img_stats = {"downloaded": 0, "skipped": 0, "failed": 0}

    def plugin(self, Net: Network):
        self.s = Net

    def download_image(self, url):
        filename = sanitize_folder_name(url.split("/")[-1].split("?")[0], max_length=120)
        local_path = os.path.join(self.img_dir, "images", filename)
        target_ref = os.path.abspath(local_path) if self.path_type == "absolute" else f"./{self.img_folder_name}/images/{filename}"
        if os.path.exists(local_path) and os.path.getsize(local_path) > 0:
            self.img_stats["skipped"] += 1
            return target_ref
        if not self.s:
            self.img_stats["failed"] += 1
            return None
        try:
            r = self.s.get(url, timeout=15)
            if r.status_code != 200:
                self.img_stats["failed"] += 1
                return None
            with open(local_path, "wb") as f:
                f.write(r.content)
            if os.path.exists(local_path) and os.path.getsize(local_path) > 0:
                self.img_stats["downloaded"] += 1
                return target_ref
        except Exception:
            self.img_stats["failed"] += 1
            return None
        self.img_stats["failed"] += 1
        return None

    def format_text(self, text):
        lines = [line.replace("<", "&lt;") for line in _split_html_lines(text)]
        return "\n\n".join(lines)

    def add_cover(self, text, pics=None):
        self.f.write(f"# {self.raw_name}\n\n")
        self.f.write(f"**来源**: [{self.url}]({self.url})\n\n")
        self.f.write("## 简介\n\n")
        self.f.write(f"{self.format_text(text)}\n\n")
        if pics:
            for pic_url in pics:
                if self.mode == "local":
                    local_path = self.download_image(pic_url)
                    self.f.write(f"![图片]({local_path or pic_url})\n\n")
                else:
                    self.f.write(f"![图片]({pic_url})\n\n")
        self.f.write("---\n\n")
        self._ended_with_hr = True

    def add_text(self, text, title, pics=None):
        self.f.write(f"## {title}\n\n")
        self.f.write(f"{self.format_text(text)}\n\n")
        if pics:
            for pic_url in pics:
                if self.mode == "local":
                    local_path = self.download_image(pic_url)
                    self.f.write(f"![图片]({local_path or pic_url})\n\n")
                else:
                    self.f.write(f"![图片]({pic_url})\n\n")
        self.f.write("---\n\n")
        self._ended_with_hr = True

    def finish(self):
        if not self._ended_with_hr:
            self.f.write("\n\n---\n\n")
        self.f.write("*本文档由 Xdnmb_downer 生成*\n\n")
        self.f.write(f"*来源: {self.url}*\n\n")
        self.f.write("*版权归属原作者及X岛匿名版所有，请在24小时内删除*\n")
        self.f.close()
        return self.filepath

    def __del__(self):
        if hasattr(self, "f") and not self.f.closed:
            self.f.close()


def _render_xdao_content_html(text):
    """将 X岛 原始 HTML 正文安全渲染为经典绿字引用 + >>No.xxxx 跳转链接 + 安科骰子 + 隐藏黑幕"""
    if not text:
        return ""
    raw = str(text).replace("\r\n", "\n").replace("\r", "\n")
    raw = re.sub(r"<br\s*/?>\n?", "\n", raw, flags=re.IGNORECASE)
    # 保护隐藏黑幕 span 与官方骰子 <b>/<small> 标签（避免被通用标签剥离误伤）
    raw = re.sub(
        r'<span[^>]*class=["\'][^"\']*h-hidden-text[^"\']*["\'][^>]*>(.*?)</span>',
        r"[h]\1[/h]",
        raw,
        flags=re.IGNORECASE | re.DOTALL,
    )
    raw = re.sub(r"<b>(.*?)</b>", r"[[B]]\1[[/B]]", raw, flags=re.IGNORECASE | re.DOTALL)
    raw = re.sub(r"<small>(.*?)</small>", r"[[SMALL]]\1[[/SMALL]]", raw, flags=re.IGNORECASE | re.DOTALL)
    raw = re.sub(r"<[^>]+>", "", raw)
    raw = html_unescape(raw)

    rendered_lines = []
    blank_streak = 0
    for line in raw.split("\n"):
        stripped = line.strip()
        if not stripped:
            blank_streak += 1
            if blank_streak == 1 and rendered_lines:
                rendered_lines.append("")
            continue
        blank_streak = 0
        escaped = xml_escape(stripped)
        escaped = re.sub(
            r"\[h\](.*?)\[/h\]",
            r'<span class="h-hidden-text">\1</span>',
            escaped,
            flags=re.IGNORECASE,
        )
        escaped = re.sub(r"\[\[B\]\](.*?)\[\[/B\]\]", r'<b class="h-dice-val">\1</b>', escaped)
        escaped = re.sub(r"\[\[SMALL\]\](.*?)\[\[/SMALL\]\]", r'<small class="h-dice-range">\1</small>', escaped)
        escaped = re.sub(
            r"&gt;&gt;No\.(\d+)",
            r'<a class="h-ref-link" data-ref="\1" href="#no-\1">&gt;&gt;No.\1</a>',
            escaped,
        )
        if stripped.startswith(">") and not stripped.startswith(">>No."):
            escaped = f'<span class="h-quote">{escaped}</span>'
        rendered_lines.append(escaped)

    while rendered_lines and rendered_lines[-1] == "":
        rendered_lines.pop()
    return "<br />\n".join(rendered_lines)


class HtmlExporter:
    """经典 X岛/A岛 风格单文件 HTML 导出器（零外部依赖，双击即看）"""

    _CSS = """
:root { --content-size: 16px; }
* { box-sizing: border-box; }
html {
  background: #ffffee;
  color: #800000;
  font: 400 14px / 20px "Helvetica Neue", Helvetica, Arial, "PingFang SC", "Microsoft YaHei", sans-serif;
  scroll-behavior: smooth;
}
body { margin: 0; padding: 0 0 72px; }
a { color: #07d; text-decoration: none; }
a:hover { color: #059; text-decoration: underline; }

.h-topbar {
  max-width: 1200px;
  margin: 0 auto;
  padding: 12px 35px 8px;
  font-size: 13px;
  color: #707070;
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
}
.h-topbar-actions { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; }
.h-search-input {
  border: 1px solid #d9bfb7;
  background: #fffdf5;
  color: #800000;
  font-size: 12px;
  padding: 3px 8px;
  border-radius: 3px;
  width: 170px;
  outline: none;
}
.h-search-input:focus { border-color: #cc1105; }
.h-toggle-btn {
  border: 1px solid #d9bfb7;
  background: #f0e0d6;
  color: #800000;
  font-size: 12px;
  padding: 3px 9px;
  border-radius: 3px;
  cursor: pointer;
}
.h-toggle-btn:hover { background: #e8cfc0; }
.h-toggle-btn.active { background: #cc1105; color: #fff; border-color: #cc1105; }
mark.h-search-hl {
  background: #ffe57f;
  color: #2b1900;
  padding: 0 2px;
  border-radius: 2px;
}
html.dark mark.h-search-hl {
  background: #7c5a10;
  color: #fff3c4;
}

.h-page-title {
  max-width: 1200px;
  margin: 4px auto 14px;
  padding: 0 35px 10px;
  text-align: center;
  font-size: 20px;
  font-weight: 700;
  color: #800000;
  border-bottom: 1px solid #e2d1c7;
}

.uk-container {
  max-width: 1200px;
  margin: 0 auto;
  padding: 0 35px;
}

.h-threads-item-main {
  padding: 4px 0 12px;
  overflow: hidden;
  transition: box-shadow 0.25s ease;
}
.h-threads-item-main.h-selected,
.h-threads-item-reply-main.h-selected {
  box-shadow: 0 0 5px 1px #07d;
}

.h-threads-info {
  font-size: 14px;
  line-height: 20px;
  word-break: break-word;
}
.h-threads-info-title { font-weight: 700; color: #cc1105; margin-right: 5px; }
.h-threads-info-email { font-weight: 700; color: #117743; margin-right: 5px; }
.h-threads-info-createdat { color: #800000; margin-right: 5px; }
.h-threads-info-uid { color: #800000; margin-right: 4px; }
.h-po-badge { color: #2d7091; font-size: 11px; line-height: 16px; margin-right: 5px; }
.h-threads-info-id { color: #07d; }

.h-threads-content {
  font-size: var(--content-size);
  line-height: 1.55;
  margin: 15px 40px;
  color: #800000;
  word-break: break-word;
}
.h-quote, .h-ref-link { color: #789922; }
.h-ref-link:hover { color: #567014; text-decoration: underline; }
.h-dice-val { font-weight: 700; color: #cc1105; padding: 0 1px; }
.h-dice-range { font-size: 0.8em; color: #8d7668; margin-left: 1px; }
.h-ref-missing { font-size: 13px; color: #707070; padding: 4px 2px; }
.h-hidden-text {
  background: #666;
  color: #666;
  padding: 0 3px;
  border-radius: 2px;
  transition: background 0.15s, color 0.15s;
}
.h-hidden-text:hover { background: transparent; color: #800000; }

.h-threads-img-box {
  display: inline-block;
  margin: 8px 20px 6px 40px;
  vertical-align: top;
}
.h-threads-img-tool {
  display: none;
  margin-bottom: 6px;
  font-size: 12px;
  gap: 10px;
}
.h-threads-img-tool-btn { color: #07d; cursor: pointer; }
.h-threads-img-tool-btn:hover { color: #059; text-decoration: underline; }
.h-threads-img-a { display: inline-block; cursor: zoom-in; }
.h-threads-img {
  display: block;
  max-width: 250px;
  max-height: 320px;
  border: 0;
  object-fit: contain;
}
.h-threads-img-box.h-active { display: block; margin: 10px 40px; }
.h-threads-img-box.h-active .h-threads-img-tool { display: flex; }
.h-threads-img-box.h-active .h-threads-img-a { display: block; cursor: zoom-out; }
.h-threads-img-box.h-active .h-threads-img { max-width: 100%; max-height: none; }

.h-threads-item-replies { margin-top: 6px; }
.h-threads-item-reply {
  display: table;
  margin-bottom: 4px;
  max-width: 100%;
}
.h-threads-item-reply-icon {
  display: table-cell;
  vertical-align: top;
  width: 46px;
  padding: 2px 6px 0 0;
  text-align: right;
  font-size: 12px;
  line-height: 16px;
  color: #8d7668;
  user-select: none;
  white-space: nowrap;
}
.h-floor-po-tag { color: #117743; font-weight: 700; display: block; }
.h-floor-num { color: #8d7668; font-size: 11px; display: block; }
.h-threads-item-reply-main {
  display: table-cell;
  background: #f0e0d6;
  padding: 4px 10px 2px;
  max-width: 1050px;
  transition: box-shadow 0.25s ease;
}

.h-pagination {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 4px;
  margin: 14px 0;
  font-size: 13px;
}
.h-page-btn {
  border: 1px solid #d9bfb7;
  background: #f0e0d6;
  color: #800000;
  padding: 3px 9px;
  border-radius: 2px;
  cursor: pointer;
  font-size: 12px;
  line-height: 18px;
}
.h-page-btn:hover:not(:disabled) { background: #e8cfc0; }
.h-page-btn.active { background: #cc1105; color: #fff; border-color: #cc1105; font-weight: 700; }
.h-page-btn:disabled { opacity: 0.45; cursor: not-allowed; }
.h-page-ellipsis { padding: 0 4px; color: #9a7b6c; }
.h-page-jump {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  margin-left: 8px;
  font-size: 12px;
  color: #707070;
}
.h-page-input {
  width: 52px;
  border: 1px solid #d9bfb7;
  background: #fffdf5;
  color: #800000;
  padding: 2px 6px;
  border-radius: 2px;
  font-size: 12px;
  text-align: center;
}
.h-select {
  border: 1px solid #d9bfb7;
  background: #fffdf5;
  color: #800000;
  font-size: 12px;
  padding: 3px 6px;
  border-radius: 3px;
  cursor: pointer;
}
.h-empty-tip {
  padding: 24px 12px;
  color: #9a7b6c;
  font-size: 14px;
}

.h-toc-drawer {
  position: fixed;
  top: 0;
  right: 0;
  width: min(320px, 86vw);
  height: 100vh;
  background: #fffdf5;
  border-left: 1px solid #d9bfb7;
  box-shadow: -4px 0 20px rgba(0, 0, 0, 0.12);
  z-index: 980;
  display: none;
  flex-direction: column;
}
.h-toc-drawer.open { display: flex; }
.h-toc-head {
  padding: 12px 14px;
  border-bottom: 1px solid #e2d1c7;
  display: flex;
  justify-content: space-between;
  align-items: center;
  font-weight: 700;
  color: #800000;
}
.h-toc-list {
  flex: 1;
  overflow: auto;
  padding: 8px 0;
}
.h-toc-item {
  display: block;
  padding: 7px 14px;
  font-size: 13px;
  color: #800000;
  border-bottom: 1px dashed #efe2d9;
}
.h-toc-item:hover { background: #f0e0d6; text-decoration: none; }
.h-toc-floor { color: #9a7b6c; font-size: 11px; margin-right: 6px; }
.h-toc-empty { padding: 20px 14px; color: #9a7b6c; font-size: 13px; }

#h-ref-view {
  position: fixed;
  z-index: 999;
  display: none;
  max-width: min(680px, 90vw);
  max-height: 70vh;
  overflow: auto;
  background: #f0e0d6;
  border: 1px solid #000;
  padding: 6px 12px;
  box-shadow: 0 6px 20px rgba(0, 0, 0, 0.2);
}

.h-float-tools {
  position: fixed;
  right: 20px;
  bottom: 42px;
  display: flex;
  flex-direction: column;
  gap: 8px;
  z-index: 900;
}
.h-float-btn {
  width: 36px;
  height: 36px;
  border: 1px solid #e2d1c7;
  background: rgba(255, 255, 250, 0.92);
  color: #555;
  font-size: 13px;
  font-weight: 700;
  cursor: pointer;
  border-radius: 50%;
  box-shadow: 0 2px 8px rgba(0, 0, 0, 0.12);
}
.h-float-btn:hover { background: #f0e0d6; color: #800000; }

.h-footer {
  max-width: 1200px;
  margin: 28px auto 0;
  padding: 14px 35px 0;
  border-top: 1px solid #e2d1c7;
  font-size: 12px;
  color: #707070;
  text-align: center;
}

html.dark { background: #1e1d1b; color: #e2d8ce; }
html.dark a { color: #6bb5ff; }
html.dark .h-page-title { color: #f0e6dc; border-bottom-color: #3a3632; }
html.dark .h-threads-info-title,
html.dark .h-dice-val { color: #ff6b5c; }
html.dark .h-dice-range,
html.dark .h-ref-missing { color: #a79d93; }
html.dark .h-threads-info-email,
html.dark .h-floor-po-tag { color: #52c47c; }
html.dark .h-threads-info-createdat,
html.dark .h-threads-info-uid,
html.dark .h-threads-content { color: #e2d8ce; }
html.dark .h-po-badge { color: #79b8ff; }
html.dark .h-threads-item-reply-main,
html.dark #h-ref-view { background: #2b2926; border-color: #555; }
html.dark .h-quote, html.dark .h-ref-link { color: #9ecb5b; }
html.dark .h-toggle-btn,
html.dark .h-search-input,
html.dark .h-page-btn,
html.dark .h-page-input,
html.dark .h-select { background: #2b2926; color: #e2d8ce; border-color: #4a453f; }
html.dark .h-page-btn.active { background: #cc1105; color: #fff; border-color: #cc1105; }
html.dark .h-toc-drawer { background: #242220; border-left-color: #3a3632; }
html.dark .h-toc-head, html.dark .h-toc-item { color: #e2d8ce; border-color: #3a3632; }
html.dark .h-toc-item:hover { background: #33302c; }
html.dark .h-float-btn { background: #2b2926; color: #e2d8ce; border-color: #4a453f; }
html.dark .h-footer { border-top-color: #3a3632; color: #9b9288; }

@media (max-width: 640px) {
  .uk-container, .h-topbar, .h-page-title, .h-footer { padding-left: 10px; padding-right: 10px; }
  .h-threads-content { margin: 10px 8px; }
  .h-threads-img-box { margin: 6px 8px; }
  .h-threads-item-reply-icon { width: 34px; padding-right: 4px; }
  .h-threads-item-reply-main { padding: 4px 8px 2px; }
}
""".strip()

    _JS = """
(function() {
  var dataNode = document.getElementById('h-thread-data');
  var DATA = dataNode ? JSON.parse(dataNode.textContent) : { threadId: 0, main: {}, replies: [] };
  var THREAD_ID = DATA.threadId;
  var ALL_REPLIES = DATA.replies || [];
  var POST_MAP = {};
  if (DATA.main && DATA.main.id !== undefined) POST_MAP[String(DATA.main.id)] = DATA.main;
  ALL_REPLIES.forEach(function(r) { POST_MAP[String(r.id)] = r; });

  var STORAGE_KEY = 'xdnmb_page_' + THREAD_ID;
  var STORAGE_PS_KEY = 'xdnmb_ps_' + THREAD_ID;
  var poOnly = false;
  var searchQuery = '';
  var pageSize = Number(localStorage.getItem(STORAGE_PS_KEY) || 20);
  if ([20, 50, 100, 0].indexOf(pageSize) === -1) pageSize = 20;
  var currentPage = 1;
  var filteredReplies = ALL_REPLIES.slice();

  var listEl = document.getElementById('h-replies-list');
  var pagerTop = document.getElementById('h-pager-top');
  var pagerBottom = document.getElementById('h-pager-bottom');
  var countEl = document.getElementById('h-reply-count');
  var pageSizeSelect = document.getElementById('h-page-size');
  var refBox = document.getElementById('h-ref-view');

  if (pageSizeSelect) pageSizeSelect.value = String(pageSize);

  function esc(str) {
    return String(str || '').replace(/[&<>"']/g, function(ch) {
      return ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[ch];
    });
  }

  function renderImg(post) {
    if (!post.local_img && !post.img) return '';
    var full = post.local_img || ('https://image.nmb.best/image/' + post.img + (post.ext || ''));
    var thumb = post.local_img || ('https://image.nmb.best/thumb/' + post.img + (post.ext || ''));
    return '<div class="h-threads-img-box">'
      + '<div class="h-threads-img-tool">'
      + '<span class="h-threads-img-tool-btn h-img-collapse">[收起]</span>'
      + '<a class="h-threads-img-tool-btn" href="' + esc(full) + '" target="_blank" rel="noopener">[查看大图]</a>'
      + '</div>'
      + '<a class="h-threads-img-a" href="' + esc(full) + '" target="_blank" rel="noopener">'
      + '<img class="h-threads-img" src="' + esc(thumb) + '" data-full="' + esc(full) + '" '
      + 'onerror="if(this.src!==this.dataset.full)this.src=this.dataset.full" loading="lazy" alt="配图" />'
      + '</a></div>';
  }

  function renderCardInner(post, isMain) {
    var titleHtml = (post.title && post.title !== '无标题')
      ? '<span class="h-threads-info-title">' + esc(post.title) + '</span>' : '';
    var nameHtml = (post.name && post.name !== '无名氏')
      ? '<span class="h-threads-info-email">' + esc(post.name) + '</span>' : '';
    var poBadge = (post.is_po && !isMain) ? '<span class="h-po-badge">(PO主)</span>' : '';
    return '<div class="h-threads-info">'
      + titleHtml + nameHtml
      + '<span class="h-threads-info-createdat">' + esc(post.time) + '</span>'
      + '<span class="h-threads-info-uid">ID:' + esc(post.uid) + '</span>'
      + poBadge
      + '<a class="h-threads-info-id" href="#no-' + post.id + '">No.' + post.id + '</a>'
      + '</div>'
      + renderImg(post)
      + '<div class="h-threads-content">' + (post.body_html || '') + '</div>';
  }

  function renderReplyRow(r) {
    var icon = r.is_po
      ? '<span class="h-floor-po-tag">『Po』</span><span class="h-floor-num">' + r.floor + '</span>'
      : '<span>『' + r.floor + '』</span>';
    return '<div id="no-' + r.id + '" class="h-threads-item-reply" data-is-po="' + (r.is_po ? '1' : '0') + '">'
      + '<div class="h-threads-item-reply-icon">' + icon + '</div>'
      + '<div class="h-threads-item-reply-main">' + renderCardInner(r, false) + '</div>'
      + '</div>';
  }

  function getTotalPages() {
    if (!filteredReplies.length) return 1;
    if (pageSize <= 0) return 1;
    return Math.max(1, Math.ceil(filteredReplies.length / pageSize));
  }

  function buildPagerHtml(page, totalPages) {
    if (totalPages <= 1 && pageSize > 0) {
      return '';
    }
    if (pageSize <= 0) {
      return '<span class="h-page-jump">已展开全部 ' + filteredReplies.length + ' 条回复</span>';
    }
    var parts = [];
    parts.push('<button class="h-page-btn" data-p="1"' + (page <= 1 ? ' disabled' : '') + '>首页</button>');
    parts.push('<button class="h-page-btn" data-p="' + (page - 1) + '"' + (page <= 1 ? ' disabled' : '') + '>上一页</button>');

    var pages = [];
    var win = 2;
    pages.push(1);
    var start = Math.max(2, page - win);
    var end = Math.min(totalPages - 1, page + win);
    if (start > 2) pages.push('...');
    for (var i = start; i <= end; i++) pages.push(i);
    if (end < totalPages - 1) pages.push('...');
    if (totalPages > 1) pages.push(totalPages);

    pages.forEach(function(p) {
      if (p === '...') {
        parts.push('<span class="h-page-ellipsis">…</span>');
      } else {
        parts.push('<button class="h-page-btn' + (p === page ? ' active' : '') + '" data-p="' + p + '">' + p + '</button>');
      }
    });

    parts.push('<button class="h-page-btn" data-p="' + (page + 1) + '"' + (page >= totalPages ? ' disabled' : '') + '>下一页</button>');
    parts.push('<button class="h-page-btn" data-p="' + totalPages + '"' + (page >= totalPages ? ' disabled' : '') + '>末页(' + totalPages + ')</button>');
    parts.push(
      '<span class="h-page-jump">跳至 '
      + '<input class="h-page-input" type="number" min="1" max="' + totalPages + '" value="' + page + '" />'
      + ' 页 <button class="h-page-btn h-page-go" type="button">跳转</button></span>'
    );
    return parts.join('');
  }

  function bindPagerEvents(container) {
    if (!container) return;
    container.querySelectorAll('.h-page-btn[data-p]').forEach(function(btn) {
      btn.addEventListener('click', function() {
        goPage(Number(btn.dataset.p), true);
      });
    });
    var inp = container.querySelector('.h-page-input');
    var goBtn = container.querySelector('.h-page-go');
    function doJump() {
      if (!inp) return;
      var val = parseInt(inp.value, 10);
      if (!isNaN(val)) goPage(val, true);
    }
    if (goBtn) goBtn.addEventListener('click', doJump);
    if (inp) {
      inp.addEventListener('keydown', function(e) {
        if (e.key === 'Enter') doJump();
      });
    }
  }

  function toggleImgBox(box, forceState) {
    if (!box) return;
    var expanded = typeof forceState === 'boolean'
      ? box.classList.toggle('h-active', forceState)
      : box.classList.toggle('h-active');
    var img = box.querySelector('.h-threads-img');
    if (expanded && img && img.dataset.full && img.src !== img.dataset.full) {
      img.src = img.dataset.full;
    }
  }

  function highlightPost(el) {
    if (!el) return;
    document.querySelectorAll('.h-selected').forEach(function(n) { n.classList.remove('h-selected'); });
    var card = el.querySelector('.h-threads-item-reply-main') || el;
    card.classList.add('h-selected');
    setTimeout(function() { card.classList.remove('h-selected'); }, 2200);
  }

  function jumpToPost(no) {
    var key = String(no);
    if (DATA.main && String(DATA.main.id) === key) {
      var mainNode = document.getElementById('no-' + key);
      if (mainNode) {
        mainNode.scrollIntoView({ behavior: 'smooth', block: 'start' });
        highlightPost(mainNode);
      }
      return;
    }
    var idx = filteredReplies.findIndex(function(r) { return String(r.id) === key; });
    if (idx === -1) {
      var rawIdx = ALL_REPLIES.findIndex(function(r) { return String(r.id) === key; });
      if (rawIdx === -1) return;
      poOnly = false;
      searchQuery = '';
      var poBtn = document.getElementById('btn-po-only');
      if (poBtn) { poBtn.classList.remove('active'); poBtn.textContent = '只看PO'; }
      var sInp = document.getElementById('h-search');
      if (sInp) sInp.value = '';
      filteredReplies = ALL_REPLIES.slice();
      idx = rawIdx;
    }
    var targetPage = pageSize > 0 ? Math.floor(idx / pageSize) + 1 : 1;
    goPage(targetPage, false);
    setTimeout(function() {
      var node = document.getElementById('no-' + key);
      if (node) {
        node.scrollIntoView({ behavior: 'smooth', block: 'center' });
        highlightPost(node);
      }
    }, 30);
  }

  function clearSearchHighlight(rootEl) {
    if (!rootEl) return;
    var marks = rootEl.querySelectorAll('mark.h-search-hl');
    marks.forEach(function(m) {
      var parent = m.parentNode;
      if (!parent) return;
      parent.replaceChild(document.createTextNode(m.textContent || ''), m);
      parent.normalize();
    });
  }

  function applySearchHighlight(rootEl, q) {
    if (!rootEl || !q) return;
    var needle = q.toLowerCase();
    var needleLen = needle.length;
    if (!needleLen) return;
    var walker = document.createTreeWalker(rootEl, NodeFilter.SHOW_TEXT, null);
    var nodes = [];
    var n;
    while ((n = walker.nextNode())) {
      if (!n.nodeValue || !n.nodeValue.trim()) continue;
      var p = n.parentNode;
      if (!p || p.nodeName === 'SCRIPT' || p.nodeName === 'STYLE' || p.nodeName === 'MARK') continue;
      if (n.nodeValue.toLowerCase().indexOf(needle) !== -1) nodes.push(n);
    }
    nodes.forEach(function(textNode) {
      var text = textNode.nodeValue;
      var lower = text.toLowerCase();
      var frag = document.createDocumentFragment();
      var pos = 0;
      var hit;
      while ((hit = lower.indexOf(needle, pos)) !== -1) {
        if (hit > pos) frag.appendChild(document.createTextNode(text.slice(pos, hit)));
        var mark = document.createElement('mark');
        mark.className = 'h-search-hl';
        mark.textContent = text.slice(hit, hit + needleLen);
        frag.appendChild(mark);
        pos = hit + needleLen;
      }
      if (pos < text.length) frag.appendChild(document.createTextNode(text.slice(pos)));
      if (textNode.parentNode) textNode.parentNode.replaceChild(frag, textNode);
    });
  }

  function renderPage() {
    var totalPages = getTotalPages();
    if (currentPage < 1) currentPage = 1;
    if (currentPage > totalPages) currentPage = totalPages;

    var slice = pageSize > 0
      ? filteredReplies.slice((currentPage - 1) * pageSize, currentPage * pageSize)
      : filteredReplies;

    if (!slice.length) {
      listEl.innerHTML = '<div class="h-empty-tip">没有符合当前筛选条件的回复</div>';
    } else {
      listEl.innerHTML = slice.map(renderReplyRow).join('');
    }

    var mainEl = document.querySelector('.h-threads-item-main');
    clearSearchHighlight(mainEl);
    if (searchQuery) {
      applySearchHighlight(mainEl, searchQuery);
      applySearchHighlight(listEl, searchQuery);
    }

    if (countEl) {
      countEl.textContent = filteredReplies.length + ' / ' + ALL_REPLIES.length + ' · 第 ' + currentPage + '/' + totalPages + ' 页';
    }
    var pagerHtml = buildPagerHtml(currentPage, totalPages);
    if (pagerTop) { pagerTop.innerHTML = pagerHtml; bindPagerEvents(pagerTop); }
    if (pagerBottom) { pagerBottom.innerHTML = pagerHtml; bindPagerEvents(pagerBottom); }

    try { localStorage.setItem(STORAGE_KEY, String(currentPage)); } catch (_) {}
  }

  function goPage(p, scrollTop) {
    var totalPages = getTotalPages();
    currentPage = Math.max(1, Math.min(totalPages, p));
    renderPage();
    if (scrollTop) {
      var topAnchor = pagerTop || listEl;
      if (topAnchor) topAnchor.scrollIntoView({ behavior: 'smooth', block: 'start' });
    }
  }

  function applyFilter() {
    var q = searchQuery.toLowerCase();
    filteredReplies = ALL_REPLIES.filter(function(r) {
      if (poOnly && !r.is_po) return false;
      if (q && (r.search_text || '').indexOf(q) === -1) return false;
      return true;
    });
    currentPage = 1;
    renderPage();
  }

  // 事件委托：图片缩放、收起、引用悬浮与跨页跳转
  document.addEventListener('click', function(e) {
    var imgA = e.target.closest('.h-threads-img-a');
    if (imgA) {
      e.preventDefault();
      toggleImgBox(imgA.closest('.h-threads-img-box'));
      return;
    }
    var colBtn = e.target.closest('.h-img-collapse');
    if (colBtn) {
      toggleImgBox(colBtn.closest('.h-threads-img-box'), false);
      return;
    }
    var refLink = e.target.closest('.h-ref-link');
    if (refLink) {
      var refNo = refLink.dataset.ref;
      e.preventDefault();
      if (POST_MAP[String(refNo)]) {
        jumpToPost(refNo);
      } else {
        window.open('https://www.nmbxd1.com/t/' + refNo, '_blank', 'noopener');
      }
    }
  });

  var refHideTimer = null;
  function scheduleRefHide(delay) {
    clearTimeout(refHideTimer);
    refHideTimer = setTimeout(function() { refBox.style.display = 'none'; }, delay || 180);
  }
  if (refBox) {
    refBox.addEventListener('mouseenter', function() { clearTimeout(refHideTimer); });
    refBox.addEventListener('mouseleave', function() { scheduleRefHide(150); });
  }

  document.addEventListener('mouseover', function(e) {
    var refLink = e.target.closest('.h-ref-link');
    if (!refLink) return;
    if (refBox && refBox.contains(refLink)) return;
    clearTimeout(refHideTimer);
    var refNo = String(refLink.dataset.ref);
    var post = POST_MAP[refNo];
    if (post) {
      var isMain = DATA.main && String(DATA.main.id) === String(post.id);
      refBox.innerHTML = renderCardInner(post, isMain);
    } else {
      refBox.innerHTML = '<div class="h-ref-missing">No.' + esc(refNo) + ' 不在当前归档中（可能为跨串引用或已被过滤），点击前往 X岛 查看</div>';
    }
    refBox.style.display = 'block';
    var x = Math.min(e.clientX + 14, window.innerWidth - refBox.offsetWidth - 16);
    var y = Math.min(e.clientY + 14, window.innerHeight - refBox.offsetHeight - 16);
    refBox.style.left = Math.max(8, x) + 'px';
    refBox.style.top = Math.max(8, y) + 'px';
  });
  document.addEventListener('mouseout', function(e) {
    var refLink = e.target.closest('.h-ref-link');
    if (refLink && (!refBox || !refBox.contains(refLink))) scheduleRefHide(180);
  });

  var poBtn = document.getElementById('btn-po-only');
  if (poBtn) {
    poBtn.addEventListener('click', function() {
      poOnly = !poOnly;
      poBtn.classList.toggle('active', poOnly);
      poBtn.textContent = poOnly ? '显示全部' : '只看PO';
      applyFilter();
    });
  }

  var searchInput = document.getElementById('h-search');
  var searchTimer = null;
  if (searchInput) {
    searchInput.addEventListener('input', function(e) {
      clearTimeout(searchTimer);
      var val = e.target.value.trim();
      searchTimer = setTimeout(function() {
        searchQuery = val;
        applyFilter();
      }, 200);
    });
    searchInput.addEventListener('keydown', function(e) {
      if (e.key === 'Enter') {
        clearTimeout(searchTimer);
        searchQuery = searchInput.value.trim();
        applyFilter();
      }
    });
  }

  if (pageSizeSelect) {
    pageSizeSelect.addEventListener('change', function(e) {
      pageSize = Number(e.target.value);
      try { localStorage.setItem(STORAGE_PS_KEY, String(pageSize)); } catch (_) {}
      currentPage = 1;
      renderPage();
    });
  }

  var FONT_KEY = 'xdnmb_html_font';
  var DARK_KEY = 'xdnmb_html_dark';
  var fontSize = 16;
  function setFontSize(val, persist) {
    fontSize = Math.max(13, Math.min(24, Number(val) || 16));
    document.documentElement.style.setProperty('--content-size', fontSize + 'px');
    if (persist !== false) {
      try { localStorage.setItem(FONT_KEY, String(fontSize)); } catch (_) {}
    }
  }
  try {
    var savedFont = Number(localStorage.getItem(FONT_KEY));
    if (savedFont >= 13 && savedFont <= 24) setFontSize(savedFont, false);
  } catch (_) {}
  var smallerBtn = document.getElementById('btn-font-dec');
  var largerBtn = document.getElementById('btn-font-inc');
  if (smallerBtn) smallerBtn.addEventListener('click', function() { setFontSize(fontSize - 1, true); });
  if (largerBtn) largerBtn.addEventListener('click', function() { setFontSize(fontSize + 1, true); });

  var tocDrawer = document.getElementById('h-toc-drawer');
  function toggleToc() { if (tocDrawer) tocDrawer.classList.toggle('open'); }
  var tocBtn = document.getElementById('btn-toc');
  var tocFloat = document.getElementById('btn-toc-float');
  var tocClose = document.getElementById('btn-toc-close');
  if (tocBtn) tocBtn.addEventListener('click', toggleToc);
  if (tocFloat) tocFloat.addEventListener('click', toggleToc);
  if (tocClose) tocClose.addEventListener('click', toggleToc);
  document.querySelectorAll('.h-toc-item').forEach(function(item) {
    item.addEventListener('click', function(e) {
      e.preventDefault();
      if (tocDrawer) tocDrawer.classList.remove('open');
      jumpToPost(item.dataset.target);
    });
  });

  var darkBtn = document.getElementById('btn-dark');
  function applyDarkMode(isDark, persist) {
    document.documentElement.classList.toggle('dark', Boolean(isDark));
    if (darkBtn) darkBtn.textContent = isDark ? '原味浅色' : '夜间模式';
    if (persist !== false) {
      try { localStorage.setItem(DARK_KEY, isDark ? '1' : '0'); } catch (_) {}
    }
  }
  try {
    if (localStorage.getItem(DARK_KEY) === '1') applyDarkMode(true, false);
  } catch (_) {}
  if (darkBtn) {
    darkBtn.addEventListener('click', function() {
      applyDarkMode(!document.documentElement.classList.contains('dark'), true);
    });
  }

  document.addEventListener('keydown', function(e) {
    var tag = (e.target && e.target.tagName) || '';
    if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return;
    if (e.key === 'ArrowLeft') goPage(currentPage - 1, true);
    else if (e.key === 'ArrowRight') goPage(currentPage + 1, true);
  });

  // 从离线书架跳转进入时自动亮出“返回离线书架”链接（单独打开文件时不显示死链）
  try {
    var params = new URLSearchParams(location.search || '');
    var backHref = params.get('back');
    var backEl = document.getElementById('h-back-shelf');
    if (backHref && backEl && !/^(javascript|data):/i.test(backHref)) {
      backEl.setAttribute('href', backHref);
      backEl.style.display = 'inline';
      var sepEl = document.getElementById('h-back-sep');
      if (sepEl) sepEl.style.display = 'inline';
      var brandEl = document.getElementById('h-brand-crumb');
      if (brandEl) brandEl.style.display = 'none';
    }
  } catch (_) {}

  // 初始页码恢复（支持 #no-xxxx / #p=N / localStorage）
  var hash = location.hash || '';
  if (hash.indexOf('#no-') === 0) {
    renderPage();
    jumpToPost(hash.slice(4));
  } else {
    var savedPage = Number(localStorage.getItem(STORAGE_KEY) || 1);
    if (hash.indexOf('#p=') === 0) savedPage = Number(hash.slice(3)) || savedPage;
    currentPage = Math.max(1, savedPage);
    renderPage();
  }
})();
""".strip()

    def __init__(self, name, thread_id, url, output_dir=".tmp", mode="online", filename_suffix="", index_href=""):
        self.raw_name = str(name) if name else f"串_{thread_id}"
        self.name = sanitize_folder_name(self.raw_name)
        self.file_stem = f"{self.name}{filename_suffix}"
        self.thread_id = thread_id
        self.url = str(url)
        self.output_dir = output_dir
        self.mode = mode
        self.index_href = index_href
        self.s = None
        mkdir(self.output_dir)
        self.img_folder_name = f"{self.file_stem}_files"
        self.img_dir = os.path.join(self.output_dir, self.img_folder_name, "images")
        self.filepath = os.path.join(self.output_dir, f"{self.file_stem}.html")
        self.main_post = None
        self.replies = []
        self.po_hashes = set()

    def plugin(self, Net: Network):
        self.s = Net

    def set_po_hashes(self, hashes):
        self.po_hashes = {str(h).strip() for h in (hashes or []) if str(h).strip()}

    def set_main_post(self, post: dict):
        self.main_post = dict(post or {})
        main_hash = (self.main_post.get("user_hash") or "").strip()
        if main_hash:
            self.po_hashes.add(main_hash)

    def add_reply(self, reply: dict):
        self.replies.append(dict(reply or {}))

    def _download_local_images(self, posts: list, progress_cb=None) -> dict:
        """在 mode='local' 下并发下载所有不重复配图，返回 {img_key: 相对路径}"""
        if self.mode != "local" or not self.s:
            return {}
        tasks = {}
        for post in posts:
            img = (post.get("img") or "").strip()
            if not img:
                continue
            ext = (post.get("ext") or "").strip()
            key = f"{img}{ext}"
            if key not in tasks:
                tasks[key] = f"https://image.nmb.best/image/{key}"
        if not tasks:
            return {}
        mkdir(self.img_dir)

        def _fetch(item):
            key, url = item
            filename = sanitize_folder_name(key.replace("/", "_"), max_length=120)
            local_path = os.path.join(self.img_dir, filename)
            rel_path = f"./{url_quote(self.img_folder_name)}/images/{url_quote(filename)}"
            if os.path.exists(local_path) and os.path.getsize(local_path) > 0:
                return key, rel_path, "skipped"
            try:
                r = self.s.get(url, timeout=15)
                if r.status_code == 200 and r.content:
                    with open(local_path, "wb") as f:
                        f.write(r.content)
                    return key, rel_path, "downloaded"
            except Exception:
                pass
            return key, "", "failed"

        mapping = {}
        total = len(tasks)
        done = skipped = failed = 0
        with ThreadPoolExecutor(max_workers=6) as pool:
            futures = [pool.submit(_fetch, it) for it in tasks.items()]
            for fut in as_completed(futures):
                k, rel, status = fut.result()
                done += 1
                if status == "skipped":
                    skipped += 1
                elif status == "failed":
                    failed += 1
                if rel:
                    mapping[k] = rel
                if progress_cb:
                    progress_cb(done, total, skipped, failed)
        return mapping

    def _render_img_html(self, post: dict, local_img: str = ""):
        img = (post.get("img") or "").strip()
        if not local_img and not img:
            return ""
        ext = (post.get("ext") or "").strip()
        full_url = local_img or f"https://image.nmb.best/image/{img}{ext}"
        thumb_url = local_img or f"https://image.nmb.best/thumb/{img}{ext}"
        esc_full = xml_escape(full_url)
        esc_thumb = xml_escape(thumb_url)
        return (
            '<div class="h-threads-img-box">'
            '<div class="h-threads-img-tool">'
            '<span class="h-threads-img-tool-btn h-img-collapse">[收起]</span>'
            f'<a class="h-threads-img-tool-btn" href="{esc_full}" target="_blank" rel="noopener">[查看大图]</a>'
            '</div>'
            f'<a class="h-threads-img-a" href="{esc_full}" target="_blank" rel="noopener">'
            f'<img class="h-threads-img" src="{esc_thumb}" data-full="{esc_full}" '
            f'onerror="if(this.src!==this.dataset.full)this.src=this.dataset.full" loading="lazy" alt="配图" />'
            "</a></div>"
        )

    def _render_meta_html(self, post: dict, is_main: bool = False):
        raw_title = str(post.get("title") or "").strip()
        raw_name = str(post.get("name") or "").strip()
        title_html = (
            f'<span class="h-threads-info-title">{xml_escape(raw_title)}</span>'
            if (raw_title and raw_title != "无标题") else ""
        )
        name_html = (
            f'<span class="h-threads-info-email">{xml_escape(raw_name)}</span>'
            if (raw_name and raw_name != "无名氏") else ""
        )
        created = xml_escape(str(post.get("now") or post.get("time") or ""))
        uid = (post.get("user_hash") or "").strip()
        esc_uid = xml_escape(uid)
        pid = post.get("id", "")
        is_po = bool(uid and uid in self.po_hashes)
        po_badge = '<span class="h-po-badge">(PO主)</span>' if (is_po and not is_main) else ""
        return (
            '<div class="h-threads-info">'
            f"{title_html}{name_html}"
            f'<span class="h-threads-info-createdat">{created}</span>'
            f'<span class="h-threads-info-uid">ID:{esc_uid}</span>'
            f"{po_badge}"
            f'<a class="h-threads-info-id" href="#no-{pid}">No.{pid}</a>'
            "</div>"
        )

    def finish(self, progress_cb=None):
        main = self.main_post or {"id": self.thread_id, "title": self.raw_name, "content": ""}
        main_id = main.get("id", self.thread_id)
        local_map = self._download_local_images([main] + self.replies, progress_cb=progress_cb)

        main_img_key = f"{(main.get('img') or '').strip()}{(main.get('ext') or '').strip()}"
        main_local_img = local_map.get(main_img_key, "")
        main_meta = self._render_meta_html(main, is_main=True)
        main_img = self._render_img_html(main, local_img=main_local_img)
        main_body = _render_xdao_content_html(main.get("content", ""))

        main_record = {
            "id": main_id,
            "title": str(main.get("title") or "").strip(),
            "name": str(main.get("name") or "").strip(),
            "time": str(main.get("now") or main.get("time") or ""),
            "uid": (main.get("user_hash") or "").strip(),
            "img": (main.get("img") or "").strip(),
            "ext": (main.get("ext") or "").strip(),
            "local_img": main_local_img,
            "is_po": True,
            "body_html": main_body,
        }

        display_title = (
            "无标题"
            if self.raw_name in (f"无标题_{self.thread_id}", f"串_{self.thread_id}")
            else self.raw_name
        )
        toc_entries = [(main_id, "主楼", display_title)]
        reply_records = []
        po_count = 0
        has_any_img = bool(main_record["img"])
        cover_img = main_local_img or (
            f"https://image.nmb.best/thumb/{main_img_key}" if main_record["img"] else ""
        )

        for idx, reply in enumerate(self.replies, start=1):
            rid = reply.get("id", idx)
            uid = (reply.get("user_hash") or "").strip()
            is_po = bool(uid and uid in self.po_hashes)
            if is_po:
                po_count += 1
            r_title = str(reply.get("title") or "").strip()
            r_name = str(reply.get("name") or "").strip()
            r_time = str(reply.get("now") or reply.get("time") or "")
            r_img = (reply.get("img") or "").strip()
            r_ext = (reply.get("ext") or "").strip()
            r_img_key = f"{r_img}{r_ext}"
            r_local_img = local_map.get(r_img_key, "")
            if r_img:
                has_any_img = True
                if not cover_img:
                    cover_img = r_local_img or f"https://image.nmb.best/thumb/{r_img_key}"
            if r_title and r_title != "无标题":
                toc_entries.append((rid, f"#{idx}", r_title))
            body_html = _render_xdao_content_html(reply.get("content", ""))
            plain_search = " ".join(
                filter(None, [r_title, r_name, uid, f"No.{rid}", " ".join(_split_html_lines(reply.get("content", "")))])
            ).lower()
            reply_records.append({
                "id": rid,
                "floor": idx,
                "title": r_title,
                "name": r_name,
                "time": r_time,
                "uid": uid,
                "img": r_img,
                "ext": r_ext,
                "local_img": r_local_img,
                "is_po": is_po,
                "body_html": body_html,
                "search_text": plain_search,
            })

        data_json = json.dumps(
            {"threadId": self.thread_id, "main": main_record, "replies": reply_records},
            ensure_ascii=False,
        ).replace("</", "<\\/")

        preview_text = " ".join(_split_html_lines(main.get("content", "")))[:140]
        meta_payload = json.dumps(
            {
                "threadId": self.thread_id,
                "title": display_title,
                "uid": main_record["uid"],
                "createdAt": main_record["time"],
                "exportedAt": datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),
                "replyCount": len(reply_records),
                "poCount": po_count,
                "hasImg": has_any_img,
                "coverImg": cover_img,
                "mode": self.mode,
                "preview": preview_text,
            },
            ensure_ascii=False,
        )

        toc_html = "".join(
            f'<a class="h-toc-item" data-target="{tid}" href="#no-{tid}">'
            f'<span class="h-toc-floor">{xml_escape(fl)}</span>{xml_escape(tt)}</a>'
            for tid, fl, tt in toc_entries
        )

        esc_title = xml_escape(display_title)
        esc_url = xml_escape(self.url)
        if self.index_href:
            home_crumb = (
                f'<a id="h-back-shelf" href="{xml_escape(self.index_href)}">← X岛离线书架</a>'
                '<span id="h-back-sep"> / </span>'
            )
        else:
            home_crumb = (
                '<a id="h-back-shelf" href="./index.html" style="display:none">← X岛离线书架</a>'
                '<span id="h-back-sep" style="display:none"> / </span>'
                '<span id="h-brand-crumb">X岛揭示板 / </span>'
            )
        html_doc = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<meta name="xdnmb-archive" content="{xml_escape(meta_payload)}" />
<title>No.{self.thread_id} - {esc_title} - X岛揭示板归档</title>
<style>
{self._CSS}
</style>
</head>
<body>
<div class="h-topbar">
  <div>{home_crumb}<a href="{esc_url}" target="_blank" rel="noopener">No.{self.thread_id}</a> / 回复 <span id="h-reply-count">{len(self.replies)} / {len(self.replies)}</span></div>
  <div class="h-topbar-actions">
    <input id="h-search" class="h-search-input" type="search" placeholder="搜串内关键词..." />
    <select id="h-page-size" class="h-select" title="每页显示条数">
      <option value="20" selected>20条/页</option>
      <option value="50">50条/页</option>
      <option value="100">100条/页</option>
      <option value="0">全部展开</option>
    </select>
    <button id="btn-toc" class="h-toggle-btn" type="button">目录 ({len(toc_entries)})</button>
    <button id="btn-font-dec" class="h-toggle-btn" type="button" title="缩小字号">A-</button>
    <button id="btn-font-inc" class="h-toggle-btn" type="button" title="放大字号">A+</button>
    <button id="btn-po-only" class="h-toggle-btn" type="button">只看PO</button>
    <button id="btn-dark" class="h-toggle-btn" type="button">夜间模式</button>
  </div>
</div>
<h1 class="h-page-title">No.{self.thread_id} - {esc_title}</h1>
<main class="uk-container">
  <div id="no-{main_id}" class="h-threads-item-main">
    {main_meta}
    {main_img}
    <div class="h-threads-content">{main_body}</div>
  </div>
  <nav id="h-pager-top" class="h-pagination"></nav>
  <div id="h-replies-list" class="h-threads-item-replies"></div>
  <nav id="h-pager-bottom" class="h-pagination"></nav>
</main>
<aside id="h-toc-drawer" class="h-toc-drawer">
  <div class="h-toc-head">
    <span>章节目录 ({len(toc_entries)})</span>
    <button id="btn-toc-close" class="h-toggle-btn" type="button">关闭</button>
  </div>
  <div class="h-toc-list">{toc_html}</div>
</aside>
<div id="h-ref-view"></div>
<div class="h-float-tools">
  <button class="h-float-btn" type="button" title="回到顶部" onclick="window.scrollTo({{top:0,behavior:'smooth'}})">▲</button>
  <button id="btn-toc-float" class="h-float-btn" type="button" title="章节目录">≡</button>
  <button class="h-float-btn" type="button" title="跳到底部" onclick="window.scrollTo({{top:document.body.scrollHeight,behavior:'smooth'}})">▼</button>
</div>
<footer class="h-footer">
  本文档由 Xdnmb_downer 生成 · 原串：<a href="{esc_url}" target="_blank" rel="noopener">{esc_url}</a> · 键盘 ← / → 快速翻页 · 版权归属原作者及X岛匿名版
</footer>
<script id="h-thread-data" type="application/json">{data_json}</script>
<script>
{self._JS}
</script>
</body>
</html>
"""
        with open(self.filepath, "w", encoding="utf-8") as f:
            f.write(html_doc)
        return self.filepath


_ARCHIVE_META_RE = re.compile(
    r'<meta\s+name=["\']xdnmb-archive["\']\s+content=["\'](.*?)["\']\s*/?>',
    re.IGNORECASE,
)


def _encode_rel_url(rel_path: str) -> str:
    parts = rel_path.replace("\\", "/").split("/")
    return "/".join(url_quote(p) for p in parts if p)


def rebuild_html_catalog(root_dir=".tmp") -> dict:
    """递归扫描 root_dir 下全部 X岛归档 HTML（仅读头部 6KB），重建离线书架 index.html + catalog.js"""
    mkdir(root_dir)
    abs_root = os.path.abspath(root_dir)
    entries = []

    for cur_dir, dirs, files in os.walk(abs_root):
        dirs[:] = [d for d in dirs if not d.endswith("_files") and not d.startswith(".")]
        for fname in files:
            if not fname.lower().endswith(".html"):
                continue
            full_path = os.path.join(cur_dir, fname)
            if cur_dir == abs_root and fname.lower() == "index.html":
                continue
            try:
                with open(full_path, "r", encoding="utf-8", errors="ignore") as f:
                    head = f.read(6144)
            except Exception:
                continue
            m = _ARCHIVE_META_RE.search(head)
            if not m:
                continue
            try:
                info = json.loads(html_unescape(m.group(1)))
            except Exception:
                continue

            rel_path = os.path.relpath(full_path, abs_root).replace("\\", "/")
            rel_dir = os.path.dirname(rel_path)
            parts = [p for p in rel_dir.split("/") if p]
            if not parts or parts == ["html"]:
                group_name = "单串归档"
            elif parts[0].lower() == "html" and len(parts) > 1:
                group_name = parts[1]
            else:
                group_name = parts[0]
            back_rel = os.path.relpath(os.path.join(abs_root, "index.html"), cur_dir).replace("\\", "/")
            cover = (info.get("coverImg") or "").strip()
            if cover.startswith("./") and rel_dir:
                cover = f"{_encode_rel_url(rel_dir)}/{cover[2:]}"

            entries.append({
                "threadId": info.get("threadId", 0),
                "title": info.get("title") or "无标题",
                "uid": info.get("uid") or "",
                "createdAt": info.get("createdAt") or "",
                "exportedAt": info.get("exportedAt") or "",
                "replyCount": int(info.get("replyCount") or 0),
                "poCount": int(info.get("poCount") or 0),
                "hasImg": bool(info.get("hasImg")),
                "coverImg": cover,
                "mode": info.get("mode") or "online",
                "preview": info.get("preview") or "",
                "group": group_name,
                "relPath": rel_path,
                "href": f"{_encode_rel_url(rel_path)}?back={url_quote(back_rel)}",
                "mtime": int(os.path.getmtime(full_path)),
            })

    entries.sort(key=lambda x: (x["mtime"], x["threadId"]), reverse=True)
    catalog_data = {
        "generatedAt": datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),
        "total": len(entries),
        "items": entries,
    }

    catalog_js_path = os.path.join(abs_root, "catalog.js")
    with open(catalog_js_path, "w", encoding="utf-8") as f:
        f.write("window.XDNMB_CATALOG = ")
        f.write(json.dumps(catalog_data, ensure_ascii=False))
        f.write(";\n")

    index_html_path = os.path.join(abs_root, "index.html")
    with open(index_html_path, "w", encoding="utf-8") as f:
        f.write(_ARCHIVE_INDEX_HTML)

    return {
        "index_path": index_html_path,
        "catalog_path": catalog_js_path,
        "count": len(entries),
        "items": entries,
    }


_ARCHIVE_INDEX_HTML = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>X岛揭示板 · 离线归档书架</title>
<style>
* { box-sizing: border-box; }
html {
  background: #ffffee;
  color: #800000;
  font: 400 14px / 20px "Helvetica Neue", Helvetica, Arial, "PingFang SC", "Microsoft YaHei", sans-serif;
}
body { margin: 0; display: flex; min-height: 100vh; }
a { color: #07d; text-decoration: none; }
a:hover { color: #059; text-decoration: underline; }

#h-menu {
  position: fixed;
  top: 0;
  left: 0;
  width: 168px;
  height: 100vh;
  background: #fff;
  color: #c00;
  border-right: 1px solid #d9bfb7;
  padding: 14px 0;
  overflow-y: auto;
  z-index: 100;
}
.menu-brand {
  text-align: center;
  font-size: 16px;
  font-weight: 700;
  color: #cc1105;
  padding: 0 12px 12px;
  border-bottom: 1px solid #f0e0d6;
}
.menu-sub {
  font-size: 11px;
  font-weight: 400;
  color: #8d7668;
  display: block;
  margin-top: 2px;
}
.menu-section {
  font-size: 11px;
  color: #9a7b6c;
  padding: 12px 14px 4px;
  font-weight: 700;
}
.menu-item {
  display: flex;
  justify-content: space-between;
  align-items: center;
  width: 100%;
  border: 0;
  background: transparent;
  color: #800000;
  text-align: left;
  padding: 7px 14px;
  font-size: 13px;
  cursor: pointer;
}
.menu-item:hover { background: #f9efe8; }
.menu-item.active { background: #ea9985; color: #fff; font-weight: 700; }
.menu-badge { font-size: 11px; opacity: 0.8; }

#h-content {
  margin-left: 168px;
  flex: 1;
  padding: 16px 32px 60px;
  max-width: 1240px;
}
.topbar {
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  align-items: center;
  gap: 10px;
  padding-bottom: 12px;
  border-bottom: 1px solid #e2d1c7;
  margin-bottom: 16px;
}
.topbar-title { font-size: 20px; font-weight: 700; color: #800000; }
.topbar-meta { font-size: 12px; color: #707070; margin-left: 8px; font-weight: 400; }
.controls { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
.h-input, .h-select, .h-btn {
  border: 1px solid #d9bfb7;
  background: #fffdf5;
  color: #800000;
  font-size: 12px;
  padding: 5px 10px;
  border-radius: 3px;
}
.h-input { width: 220px; outline: none; }
.h-input:focus { border-color: #cc1105; }
.h-btn { background: #f0e0d6; cursor: pointer; }
.h-btn:hover { background: #e8cfc0; }
.h-btn.active { background: #cc1105; color: #fff; border-color: #cc1105; }
mark.h-search-hl {
  background: #ffe57f;
  color: #2b1900;
  padding: 0 2px;
  border-radius: 2px;
}
html.dark mark.h-search-hl {
  background: #7c5a10;
  color: #fff3c4;
}
.older-wrap { margin-top: 8px; padding-top: 6px; border-top: 1px dashed #d9bfb7; }
.older-toggle {
  border: 1px solid #d9bfb7;
  background: #ffffee;
  color: #800000;
  font-size: 11px;
  padding: 2px 8px;
  border-radius: 2px;
  cursor: pointer;
}
.older-toggle:hover { background: #f8ebd8; }
.older-list { margin-top: 6px; display: none; flex-direction: column; gap: 4px; }
.older-list.open { display: flex; }
.older-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  font-size: 12px;
  padding: 4px 8px;
  background: rgba(255, 255, 238, 0.72);
  border-radius: 2px;
}
html.dark .older-wrap { border-top-color: #3a3632; }
html.dark .older-toggle { background: #262320; color: #e2d4c8; border-color: #4a433d; }
html.dark .older-row { background: rgba(34, 31, 29, 0.7); }

.thread-card {
  display: flex;
  gap: 14px;
  background: #f0e0d6;
  padding: 12px 16px;
  margin-bottom: 10px;
  border-left: 3px solid #cc1105;
  transition: box-shadow 0.2s;
}
.thread-card:hover { box-shadow: 0 2px 10px rgba(128, 0, 0, 0.12); }
.thread-thumb {
  width: 110px;
  height: 82px;
  object-fit: cover;
  border: 1px solid #d9bfb7;
  background: #ffffee;
  flex-shrink: 0;
}
.thread-main { flex: 1; min-width: 0; }
.thread-head { font-size: 14px; line-height: 22px; margin-bottom: 6px; }
.thread-title { font-weight: 700; color: #cc1105; font-size: 16px; margin-right: 8px; }
.thread-title:hover { color: #900; }
.thread-no { color: #07d; margin-right: 8px; font-size: 13px; }
.thread-uid { color: #800000; margin-right: 8px; font-size: 12px; }
.thread-tag {
  display: inline-block;
  font-size: 11px;
  padding: 1px 6px;
  border-radius: 2px;
  margin-right: 6px;
  background: #ffffee;
  color: #800000;
  border: 1px solid #d9bfb7;
}
.thread-tag.local { color: #117743; border-color: #9ec9ae; }
.thread-preview {
  font-size: 14px;
  line-height: 22px;
  color: #5c1a1a;
  margin: 4px 0 8px;
  word-break: break-word;
}
.thread-foot {
  font-size: 12px;
  color: #8d7668;
  display: flex;
  flex-wrap: wrap;
  gap: 14px;
}

.pager { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; margin-top: 16px; }
.p-btn {
  border: 1px solid #d9bfb7;
  background: #f0e0d6;
  color: #800000;
  padding: 4px 10px;
  border-radius: 2px;
  cursor: pointer;
  font-size: 12px;
}
.p-btn.active { background: #cc1105; color: #fff; border-color: #cc1105; font-weight: 700; }
.p-btn:disabled { opacity: 0.45; cursor: not-allowed; }
.empty { padding: 48px 12px; text-align: center; color: #8d7668; font-size: 14px; }

html.dark { background: #1e1d1b; color: #e2d8ce; }
html.dark a { color: #6bb5ff; }
html.dark #h-menu { background: #242220; border-right-color: #3a3632; }
html.dark .menu-brand { color: #ff6b5c; border-bottom-color: #3a3632; }
html.dark .menu-item { color: #e2d8ce; }
html.dark .menu-item:hover { background: #33302c; }
html.dark .topbar { border-bottom-color: #3a3632; }
html.dark .topbar-title { color: #f0e6dc; }
html.dark .thread-card { background: #2b2926; border-left-color: #ff6b5c; }
html.dark .thread-title { color: #ff6b5c; }
html.dark .thread-preview, html.dark .thread-uid { color: #d6cbc0; }
html.dark .thread-tag, html.dark .h-input, html.dark .h-select, html.dark .h-btn, html.dark .p-btn {
  background: #2b2926; color: #e2d8ce; border-color: #4a453f;
}
html.dark .p-btn.active { background: #cc1105; color: #fff; border-color: #cc1105; }

@media (max-width: 760px) {
  body { flex-direction: column; }
  #h-menu { position: static; width: 100%; height: auto; border-right: 0; border-bottom: 1px solid #d9bfb7; display: flex; flex-wrap: wrap; padding: 8px; gap: 4px; }
  .menu-brand, .menu-section { display: none; }
  .menu-item { width: auto; padding: 5px 10px; border-radius: 3px; }
  #h-content { margin-left: 0; padding: 14px; }
  .thread-card { flex-direction: column; }
  .thread-thumb { width: 100%; height: 160px; }
}
</style>
</head>
<body>
<aside id="h-menu">
  <div class="menu-brand">X岛离线书架<span class="menu-sub" id="gen-at"></span></div>
  <div class="menu-section">快捷视图</div>
  <div id="menu-builtin"></div>
  <div class="menu-section">归档目录</div>
  <div id="menu-groups"></div>
</aside>
<main id="h-content">
  <div class="topbar">
    <div class="topbar-title">离线归档时间线<span class="topbar-meta" id="stat-text"></span></div>
    <div class="controls">
      <input id="q" class="h-input" type="search" placeholder="搜标题 / 串号 / 饼干 / 摘要..." />
      <select id="sort" class="h-select">
        <option value="mtime">按最近导出</option>
        <option value="replies">按回复数</option>
        <option value="id">按串号</option>
      </select>
      <button id="btn-dedupe" class="h-btn" type="button" title="同一串号仅显示最新版，折叠其余旧快照">同串去重：关</button>
      <button id="btn-dark" class="h-btn" type="button">夜间模式</button>
    </div>
  </div>
  <div id="list"></div>
  <nav id="pager" class="pager"></nav>
</main>
<script src="./catalog.js"></script>
<script>
(function() {
  var CAT = window.XDNMB_CATALOG || { generatedAt: '', items: [] };
  var ITEMS = CAT.items || [];
  var filterKey = 'all';
  var query = '';
  var sortBy = 'mtime';
  var dedupeLatest = false;
  var page = 1;
  var pageSize = 20;

  var genEl = document.getElementById('gen-at');
  if (genEl) genEl.textContent = CAT.generatedAt ? ('更新于 ' + CAT.generatedAt) : '';

  function esc(s) {
    return String(s || '').replace(/[&<>"']/g, function(c) {
      return ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c];
    });
  }

  function hl(s) {
    var text = String(s || '');
    if (!query) return esc(text);
    var needle = query.toLowerCase();
    var needleLen = needle.length;
    if (!needleLen) return esc(text);
    var lower = text.toLowerCase();
    var out = '';
    var pos = 0;
    var hit;
    while ((hit = lower.indexOf(needle, pos)) !== -1) {
      if (hit > pos) out += esc(text.slice(pos, hit));
      out += '<mark class="h-search-hl">' + esc(text.slice(hit, hit + needleLen)) + '</mark>';
      pos = hit + needleLen;
    }
    if (pos < text.length) out += esc(text.slice(pos));
    return out;
  }

  function renderMenu() {
    var imgCount = ITEMS.filter(function(i) { return i.hasImg; }).length;
    var longCount = ITEMS.filter(function(i) { return i.replyCount >= 50; }).length;
    var localCount = ITEMS.filter(function(i) { return i.mode === 'local'; }).length;
    var builtins = [
      ['all', '全部归档', ITEMS.length],
      ['long', '长篇连载 (≥50)', longCount],
      ['img', '含图串', imgCount],
      ['local', '离线本地图', localCount]
    ];
    document.getElementById('menu-builtin').innerHTML = builtins.map(function(b) {
      return '<button class="menu-item' + (filterKey === b[0] ? ' active' : '') + '" data-k="' + b[0] + '">'
        + '<span>' + b[1] + '</span><span class="menu-badge">' + b[2] + '</span></button>';
    }).join('');

    var groupCounts = {};
    ITEMS.forEach(function(i) { groupCounts[i.group] = (groupCounts[i.group] || 0) + 1; });
    document.getElementById('menu-groups').innerHTML = Object.keys(groupCounts).map(function(g) {
      var key = 'g:' + g;
      return '<button class="menu-item' + (filterKey === key ? ' active' : '') + '" data-k="' + esc(key) + '">'
        + '<span>' + esc(g) + '</span><span class="menu-badge">' + groupCounts[g] + '</span></button>';
    }).join('');

    document.querySelectorAll('.menu-item').forEach(function(btn) {
      btn.addEventListener('click', function() {
        filterKey = btn.dataset.k;
        page = 1;
        renderMenu();
        renderList();
      });
    });
  }

  function getFiltered() {
    var q = query.toLowerCase();
    var res = ITEMS.filter(function(it) {
      if (filterKey === 'long' && it.replyCount < 50) return false;
      if (filterKey === 'img' && !it.hasImg) return false;
      if (filterKey === 'local' && it.mode !== 'local') return false;
      if (filterKey.indexOf('g:') === 0 && it.group !== filterKey.slice(2)) return false;
      if (q) {
        var hay = (it.title + ' No.' + it.threadId + ' ' + it.uid + ' ' + it.preview + ' ' + it.group).toLowerCase();
        if (hay.indexOf(q) === -1) return false;
      }
      return true;
    });
    res.sort(function(a, b) {
      if (sortBy === 'replies') return b.replyCount - a.replyCount;
      if (sortBy === 'id') return Number(b.threadId) - Number(a.threadId);
      return b.mtime - a.mtime;
    });
    if (!dedupeLatest) return res;
    var groups = {};
    res.forEach(function(it) {
      var key = String(it.threadId || it.href);
      if (!groups[key]) groups[key] = [];
      groups[key].push(it);
    });
    var deduped = [];
    Object.keys(groups).forEach(function(key) {
      var arr = groups[key].slice().sort(function(a, b) {
        if ((b.mtime || 0) !== (a.mtime || 0)) return (b.mtime || 0) - (a.mtime || 0);
        return (b.replyCount || 0) - (a.replyCount || 0);
      });
      var primary = Object.assign({}, arr[0], { _older: arr.slice(1) });
      deduped.push(primary);
    });
    deduped.sort(function(a, b) {
      if (sortBy === 'replies') return b.replyCount - a.replyCount;
      if (sortBy === 'id') return Number(b.threadId) - Number(a.threadId);
      return b.mtime - a.mtime;
    });
    return deduped;
  }

  function renderList() {
    var list = getFiltered();
    var totalPages = Math.max(1, Math.ceil(list.length / pageSize));
    if (page > totalPages) page = totalPages;
    var slice = list.slice((page - 1) * pageSize, page * pageSize);

    var collapsedCount = dedupeLatest ? list.reduce(function(sum, it) { return sum + (it._older ? it._older.length : 0); }, 0) : 0;
    document.getElementById('stat-text').textContent = '共 ' + list.length + ' 串'
      + (collapsedCount > 0 ? ('（已折叠 ' + collapsedCount + ' 份旧快照）') : '')
      + ' · 第 ' + page + '/' + totalPages + ' 页';
    var box = document.getElementById('list');
    if (!slice.length) {
      box.innerHTML = '<div class="empty">还没有匹配的离线串归档（请确认已解压完整文件夹，或在下载器中勾选导出 HTML）</div>';
    } else {
      box.innerHTML = slice.map(function(it, idx) {
        var safeHref = esc(it.href);
        var thumb = it.coverImg
          ? '<a href="' + safeHref + '"><img class="thread-thumb" src="' + esc(it.coverImg) + '" loading="lazy" alt="封面" /></a>'
          : '';
        var modeTag = it.mode === 'local'
          ? '<span class="thread-tag local">本地图</span>'
          : '<span class="thread-tag">在线图</span>';
        var olderHtml = '';
        if (it._older && it._older.length) {
          var oid = 'older-' + page + '-' + idx;
          olderHtml = '<div class="older-wrap">'
            + '<button type="button" class="older-toggle" data-target="' + oid + '">折叠了 ' + it._older.length + ' 份旧快照 ▾</button>'
            + '<div id="' + oid + '" class="older-list">'
            + it._older.map(function(o) {
                return '<div class="older-row">'
                  + '<a href="' + esc(o.href) + '">' + hl(o.title) + '</a>'
                  + '<span class="thread-tag">' + hl(o.group) + '</span>'
                  + '<span>回复：' + o.replyCount + '</span>'
                  + (o.exportedAt ? '<span>归档于：' + esc(o.exportedAt) + '</span>' : '')
                  + '</div>';
              }).join('')
            + '</div></div>';
        }
        return '<article class="thread-card">' + thumb
          + '<div class="thread-main">'
          + '<div class="thread-head">'
          + '<a class="thread-title" href="' + safeHref + '">' + hl(it.title) + '</a>'
          + '<span class="thread-no">' + hl('No.' + it.threadId) + '</span>'
          + (it.uid ? '<span class="thread-uid">' + hl('ID:' + it.uid) + '</span>' : '')
          + modeTag
          + '<span class="thread-tag">' + hl(it.group) + '</span>'
          + '</div>'
          + '<div class="thread-preview">' + hl(it.preview || '(无文字摘要)') + '</div>'
          + '<div class="thread-foot">'
          + '<span>回复：' + it.replyCount + '（PO：' + it.poCount + '）</span>'
          + (it.createdAt ? '<span>原串时间：' + esc(it.createdAt) + '</span>' : '')
          + (it.exportedAt ? '<span>归档于：' + esc(it.exportedAt) + '</span>' : '')
          + '</div>' + olderHtml + '</div></article>';
      }).join('');
      box.querySelectorAll('.older-toggle').forEach(function(btn) {
        btn.addEventListener('click', function() {
          var target = document.getElementById(btn.dataset.target);
          if (!target) return;
          var opened = target.classList.toggle('open');
          btn.textContent = btn.textContent.replace(/[▾▴]/, opened ? '▴' : '▾');
        });
      });
    }

    var pager = document.getElementById('pager');
    if (totalPages <= 1) {
      pager.innerHTML = '';
    } else {
      var pages = [1];
      var s = Math.max(2, page - 2);
      var e = Math.min(totalPages - 1, page + 2);
      if (s > 2) pages.push('...');
      for (var p = s; p <= e; p++) pages.push(p);
      if (e < totalPages - 1) pages.push('...');
      if (totalPages > 1) pages.push(totalPages);

      var html = '<button class="p-btn" data-p="1"' + (page <= 1 ? ' disabled' : '') + '>首页</button>'
        + '<button class="p-btn" data-p="' + (page - 1) + '"' + (page <= 1 ? ' disabled' : '') + '>上一页</button>';
      pages.forEach(function(item) {
        if (item === '...') html += '<span style="padding:0 4px;color:#9a7b6c;">…</span>';
        else html += '<button class="p-btn' + (item === page ? ' active' : '') + '" data-p="' + item + '">' + item + '</button>';
      });
      html += '<button class="p-btn" data-p="' + (page + 1) + '"' + (page >= totalPages ? ' disabled' : '') + '>下一页</button>'
        + '<button class="p-btn" data-p="' + totalPages + '"' + (page >= totalPages ? ' disabled' : '') + '>末页(' + totalPages + ')</button>';
      pager.innerHTML = html;
      pager.querySelectorAll('.p-btn[data-p]').forEach(function(b) {
        b.addEventListener('click', function() {
          page = Number(b.dataset.p);
          renderList();
          window.scrollTo({ top: 0, behavior: 'smooth' });
        });
      });
    }
  }

  document.getElementById('q').addEventListener('input', function(e) {
    query = e.target.value.trim();
    page = 1;
    renderList();
  });
  document.getElementById('sort').addEventListener('change', function(e) {
    sortBy = e.target.value;
    page = 1;
    renderList();
  });
  var DARK_KEY = 'xdnmb_html_dark';
  var DEDUPE_KEY = 'xdnmb_shelf_dedupe';
  var dedupeBtn = document.getElementById('btn-dedupe');
  function applyDedupe(on, persist) {
    dedupeLatest = Boolean(on);
    if (dedupeBtn) {
      dedupeBtn.classList.toggle('active', dedupeLatest);
      dedupeBtn.textContent = dedupeLatest ? '同串去重：开' : '同串去重：关';
    }
    if (persist !== false) {
      try { localStorage.setItem(DEDUPE_KEY, dedupeLatest ? '1' : '0'); } catch (_) {}
    }
  }
  try {
    if (localStorage.getItem(DEDUPE_KEY) === '1') applyDedupe(true, false);
  } catch (_) {}
  if (dedupeBtn) {
    dedupeBtn.addEventListener('click', function() {
      applyDedupe(!dedupeLatest, true);
      page = 1;
      renderList();
    });
  }
  var darkBtn = document.getElementById('btn-dark');
  function applyDark(on, persist) {
    var isDark = Boolean(on);
    document.documentElement.classList.toggle('dark', isDark);
    if (darkBtn) darkBtn.textContent = isDark ? '原味浅色' : '夜间模式';
    if (persist !== false) {
      try { localStorage.setItem(DARK_KEY, isDark ? '1' : '0'); } catch (_) {}
    }
  }
  try {
    if (localStorage.getItem(DARK_KEY) === '1') applyDark(true, false);
  } catch (_) {}
  if (darkBtn) {
    darkBtn.addEventListener('click', function() {
      applyDark(!document.documentElement.classList.contains('dark'), true);
    });
  }

  renderMenu();
  renderList();
})();
</script>
</body>
</html>
"""
