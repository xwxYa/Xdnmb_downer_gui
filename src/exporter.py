from concurrent.futures import ThreadPoolExecutor, as_completed
from html import escape as xml_escape, unescape as html_unescape
import mimetypes
import os
import re
import shutil
import sys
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

    def download(self, urls: list):
        if not urls or self.s is None:
            return []
        fin = []

        def download_single(img_url):
            try:
                r = self.s.get(img_url, timeout=30)
                if r.status_code == 200:
                    filename = sanitize_folder_name(img_url.split("/")[-1].split("?")[0], max_length=120)
                    filepath = os.path.join(self.build_dir, "OEBPS", "Images", filename)
                    with open(filepath, "wb") as f:
                        f.write(r.content)
                    return filename
            except Exception:
                return None
            return None

        with ThreadPoolExecutor(max_workers=5) as executor:
            futures = [executor.submit(download_single, u) for u in urls]
            for fut in as_completed(futures):
                filename = fut.result()
                if filename:
                    if filename not in self._pic_filenames:
                        self._pic_filenames.add(filename)
                        self.pics.append(filename)
                    fin.append(filename)
        return fin

    def cover(self, text):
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
            for line in _split_html_lines(text):
                f.write(f"<p>　　{xml_escape(line)}</p>\n")
            f.write("</body>\n</html>\n")

        self.list.append({"id": "cover", "url": "Text/cover.xhtml", "title": "书籍封面"})

    def add_text(self, text, title, pics=None):
        pic_filenames = self.download(pics) if pics else []
        safe_title = xml_escape(str(title) if title else "无标题")
        chapter_filename = f"{self.id:06d}.xhtml"

        with open(os.path.join(self.build_dir, "OEBPS", "Text", chapter_filename), "w", encoding="utf-8") as f:
            f.write(f'''<?xml version="1.0" encoding="utf-8" standalone="no"?>
<!DOCTYPE html PUBLIC "-//W3C//DTD XHTML 1.1//EN"
"http://www.w3.org/TR/xhtml11/DTD/xhtml11.dtd">
<html xmlns="http://www.w3.org/1999/xhtml">
<head><title>{safe_title}</title></head>
<body>
<h3>{safe_title}</h3>\n''')
            for line in _split_html_lines(text):
                f.write(f"<p>　　{xml_escape(line)}</p>\n")
            for filename in pic_filenames:
                f.write(f'<p>　　<img src="../Images/{xml_escape(filename)}" alt=""/></p>\n')
            f.write("</body></html>")

        self.list.append({
            "id": f"ch_{self.id:06d}",
            "url": f"Text/{chapter_filename}",
            "title": str(title) if title else "无标题",
        })
        self.id += 1

    def finish(self):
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

    def plugin(self, Net: Network):
        self.s = Net

    def download_image(self, url):
        if not self.s:
            return None
        try:
            r = self.s.get(url, timeout=15)
            if r.status_code != 200:
                return None
            filename = sanitize_folder_name(url.split("/")[-1].split("?")[0], max_length=120)
            local_path = os.path.join(self.img_dir, "images", filename)
            with open(local_path, "wb") as f:
                f.write(r.content)
            if os.path.exists(local_path) and os.path.getsize(local_path) > 0:
                return os.path.abspath(local_path) if self.path_type == "absolute" else f"./{self.img_folder_name}/images/{filename}"
        except Exception:
            return None
        return None

    def format_text(self, text):
        return "\n\n".join(_split_html_lines(text))

    def add_cover(self, text):
        self.f.write(f"# {self.raw_name}\n\n")
        self.f.write(f"**来源**: [{self.url}]({self.url})\n\n")
        self.f.write("## 简介\n\n")
        self.f.write(f"{self.format_text(text)}\n\n---\n\n")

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

    def finish(self):
        self.f.write("\n\n---\n\n")
        self.f.write("*本文档由 Xdnmb_downer 生成*\n\n")
        self.f.write(f"*来源: {self.url}*\n\n")
        self.f.write("*版权归属原作者及X岛匿名版所有，请在24小时内删除*\n")
        self.f.close()
        return self.filepath

    def __del__(self):
        if hasattr(self, "f") and not self.f.closed:
            self.f.close()
