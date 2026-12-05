import os
import tempfile
import unittest
import xml.etree.ElementTree as ET
import zipfile
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient

from app import app
from cli import build_parser, parse_formats
from src.api import Xdnmb, XdnmbException, parse_thread_id, parse_cookie_fields
from src.config import ConfigStore
from src.exporter import Epub, HtmlExporter, Markdown, TXT, rebuild_html_catalog
from src.filter import ContentFilter
from src.network import Network, Header
from src.service import DownloadService, filter_replies_by_po_hashes, parse_extra_po_hashes


class TestCoreFixes(unittest.TestCase):
    def test_ini_preserves_percent_and_underscore(self):
        with tempfile.TemporaryDirectory() as tmp:
            conf = ConfigStore("test_cookie", conf_path=tmp)
            raw = "PHPSESSID=ab_cd%20ef; userhash=xy_z%3D123"
            conf.add("cookie", "cookie", raw)
            conf.save()

            conf2 = ConfigStore("test_cookie", conf_path=tmp)
            loaded, _ = conf2.load("cookie", "cookie")
            self.assertEqual(loaded, raw)

    def test_network_header_override_and_isolation(self):
        merged = Header.addheader({"user-agent": "default", "x-a": "1"}, {"user-agent": "custom", "x-b": "2"})
        self.assertEqual(merged["user-agent"], "custom")
        self.assertEqual(merged["x-a"], "1")
        self.assertEqual(merged["x-b"], "2")

        n1 = Network({})
        n2 = Network({})
        n1.changeHeader({"cookie": "A=1"})
        n2.changeHeader({"cookie": "B=2"})
        self.assertEqual(n1.default_headers["cookie"], "A=1")
        self.assertEqual(n2.default_headers["cookie"], "B=2")

    def test_xdnmb_exception_and_empty_first_page(self):
        self.assertTrue(issubclass(XdnmbException, Exception))
        self.assertEqual(parse_thread_id("https://www.nmbxd1.com/t/51340998"), 51340998)
        x = Xdnmb("PHPSESSID=1 userhash=2")
        self.assertEqual(x.s.default_headers["cookie"], "PHPSESSID=1; userhash=2")

        def broken_handle(tid, page):
            raise XdnmbException("该串不存在")

        with self.assertRaises(XdnmbException):
            x.get_all(12345, broken_handle)
        self.assertIsNone(x.err)

    def test_subscribe_cache_isolated_by_uuid(self):
        x = Xdnmb("PHPSESSID=1; userhash=2")
        mock_net = MagicMock()

        def fake_get(url, **kwargs):
            resp = MagicMock()
            if "uuid_a/page/1" in url:
                resp.json.return_value = [{"id": 100, "title": "A", "content": "a"}]
            elif "uuid_b/page/1" in url:
                resp.json.return_value = [{"id": 200, "title": "B", "content": "b"}]
            else:
                resp.json.return_value = []
            return resp

        mock_net.get.side_effect = fake_get
        x.s = mock_net

        list_a = x.subscribe("uuid_a", use_cache=False)
        list_b = x.subscribe("uuid_b", use_cache=False)
        self.assertEqual(list_a[0]["id"], 100)
        self.assertEqual(list_b[0]["id"], 200)

    def test_epub_xml_escape_and_valid_zip(self):
        with tempfile.TemporaryDirectory() as tmp:
            title = '测试/标题:带<特殊>&"字符"?'
            e = Epub(title, "https://www.nmbxd1.com/t/123?a=1&b=2", output_dir=tmp)
            e.cover("首楼 >>No.12345 & <br /> 第二行 <tag>")
            e.add_text("回复内容 >>No.99999 & 1 < 2", "标题<&>")
            epub_path = e.finish()

            self.assertTrue(os.path.exists(epub_path))
            with zipfile.ZipFile(epub_path, "r") as zf:
                infos = zf.infolist()
                self.assertEqual(infos[0].filename, "mimetype")
                self.assertEqual(infos[0].compress_type, zipfile.ZIP_STORED)
                for name in ["OEBPS/content.opf", "OEBPS/toc.ncx", "OEBPS/Text/cover.xhtml", "OEBPS/Text/000001.xhtml"]:
                    ET.fromstring(zf.read(name))

    def test_markdown_online_and_local_no_overwrite_and_abs_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            fake_net = MagicMock()
            fake_resp = MagicMock()
            fake_resp.status_code = 200
            fake_resp.content = b"\x89PNG\r\n\x1a\nfake"
            fake_net.get.return_value = fake_resp

            m_online = Markdown("测试:串", "https://www.nmbxd1.com/t/1", mode="online", output_dir=tmp)
            m_online.add_cover("简介")
            p_online = m_online.finish()

            m_local = Markdown(
                "测试:串", "https://www.nmbxd1.com/t/1",
                mode="local", path_type="absolute", output_dir=tmp, filename_suffix="_local"
            )
            m_local.plugin(fake_net)
            m_local.add_cover("简介")
            m_local.add_text("正文", "标题", ["https://image.nmb.best/image/test.png"])
            p_local = m_local.finish()

            self.assertNotEqual(p_online, p_local)
            self.assertTrue(os.path.exists(p_online))
            self.assertTrue(os.path.exists(p_local))
            with open(p_local, "r", encoding="utf-8") as f:
                md_body = f.read()
            expected_img = os.path.abspath(os.path.join(tmp, "测试_串_local_files", "images", "test.png"))
            self.assertIn(expected_img, md_body)
            self.assertTrue(os.path.exists(expected_img))

    def test_content_filter_persistence_and_case_insensitive(self):
        with tempfile.TemporaryDirectory() as tmp:
            words_file = os.path.join(tmp, "words.json")
            ContentFilter.save_words(["Mark", "插眼"], path=words_file)
            cf = ContentFilter(words_path=words_file)
            self.assertTrue(cf.is_meaningless({"content": "MARK"}))
            self.assertTrue(cf.is_meaningless({"content": " 插眼 <br />"}))
            self.assertFalse(cf.is_meaningless({"content": "正常回复内容"}))
            ContentFilter.reset_words(path=words_file)

    def test_fastapi_routes_and_static_assets(self):
        client = TestClient(app)
        r_index = client.get("/")
        self.assertEqual(r_index.status_code, 200)
        self.assertIn("Xdnmb", r_index.text)

        r_css = client.get("/static/style.css")
        self.assertEqual(r_css.status_code, 200)
        self.assertIn("#F5F4ED", r_css.text)

        r_js = client.get("/static/app.js")
        self.assertEqual(r_js.status_code, 200)

        r_state = client.get("/api/state")
        self.assertEqual(r_state.status_code, 200)
        data = r_state.json()
        self.assertIn("words", data)
        self.assertIn("guides", data)

    def test_cli_argument_parser(self):
        parser = build_parser()
        args = parser.parse_args(["dl", "51340998", "-f", "txt,epub,md,md_local", "--po", "--filter", "auto,smart"])
        self.assertEqual(args.cmd, "dl")
        self.assertEqual(args.target, "51340998")
        self.assertTrue(args.po)
        self.assertEqual(parse_formats(args.format), ["txt", "epub", "md_online", "md_local"])

    def test_json_cookie_and_html_entity_cleanup(self):
        raw_json = '[{"name":"PHPSESSID","value":"abc123"},{"name":"userhash","value":"%F9%CD"}]'
        self.assertEqual(parse_cookie_fields(raw_json), ("abc123", "%F9%CD"))

        with tempfile.TemporaryDirectory() as tmp:
            t = TXT("clean_test", output_dir=tmp)
            t.add('第一段<br />\n<br />\n<font color="#789922">&gt;引用文字</font><br />\n')
            path = t.finish()
            with open(path, "r", encoding="utf-8") as f:
                body = f.read()
            self.assertNotIn("<font", body)
            self.assertNotIn("&gt;", body)
            self.assertIn(">引用文字", body)
            self.assertNotIn("\n\n\n", body)

    def test_multi_po_filter_and_cli_arg(self):
        self.assertEqual(
            parse_extra_po_hashes("PO:AbC1234，XyZ5678  AbC1234;po:MnO9999"),
            ["AbC1234", "XyZ5678", "MnO9999"],
        )

        sample_thread = {
            "id": 67837728,
            "title": "多PO测试串",
            "user_hash": "MainPO1",
            "content": "主楼正文",
            "Replies": [
                {"id": 1, "user_hash": "MainPO1", "content": "主PO续更"},
                {"id": 2, "user_hash": "Passer1", "content": "路人催更"},
                {"id": 3, "user_hash": "AltPO22", "content": "错饼续更"},
                {"id": 4, "user_hash": "altpo22", "content": "大小写不同的路人"},
            ],
        }
        kept, whitelist = filter_replies_by_po_hashes(sample_thread, ["AltPO22"])
        self.assertEqual(whitelist, ["MainPO1", "AltPO22"])
        self.assertEqual([r["id"] for r in kept], [1, 3])

        with tempfile.TemporaryDirectory() as tmp:
            svc = DownloadService(ConfigStore("test_multi_po", conf_path=tmp))
            with patch("src.service.Xdnmb") as mock_cls:
                fake_client = MagicMock()
                fake_client.get_with_cache.return_value = dict(sample_thread)
                mock_cls.return_value = fake_client

                res = svc.download_single(
                    cookie="PHPSESSID=a; userhash=b",
                    raw_id="67837728",
                    formats=["txt"],
                    mode="po",
                    extra_po_hashes="PO:AltPO22",
                    output_dir=tmp,
                )

                # 填写额外饼干时即使选了 mode="po" 也必须改走 client.all 拉取全串
                fake_client.get_with_cache.assert_called_once_with(67837728, fake_client.all, force_refresh=False)
                self.assertEqual(res["original_replies"], 4)
                self.assertEqual(res["kept_replies"], 2)
                with open(res["files"][0], "r", encoding="utf-8") as f:
                    exported = f.read()
                self.assertIn("主PO续更", exported)
                self.assertIn("错饼续更", exported)
                self.assertNotIn("路人催更", exported)
                self.assertNotIn("大小写不同的路人", exported)

        parser = build_parser()
        args = parser.parse_args(["dl", "67837728", "--po", "--extra-po", "AltPO22,CoAuthor3"])
        self.assertEqual(args.extra_po, "AltPO22,CoAuthor3")

    def test_xdao_html_exporter(self):
        self.assertEqual(parse_formats("html,html_local,txt"), ["html_online", "html_local", "txt"])
        with tempfile.TemporaryDirectory() as tmp:
            h = HtmlExporter("测试HTML串", 67837728, "https://www.nmbxd1.com/t/67837728", output_dir=tmp)
            h.set_po_hashes(["MainPO1", "AltPO22"])
            h.set_main_post({
                "id": 67837728,
                "title": "测试HTML串",
                "name": "主楼作者",
                "now": "2026-01-10(六)22:01:01",
                "user_hash": "MainPO1",
                "content": '开头<br />\n<font color="#789922">&gt;绿字引用</font><br />\n颜值<b>8</b><small>[1,10]</small><br />\n[h]隐藏剧透[/h]<script>alert(1)</script>',
            })
            h.add_reply({
                "id": 67837762,
                "title": "无标题",
                "name": "无名氏",
                "now": "2026-01-10(六)22:03:35",
                "user_hash": "AltPO22",
                "img": "2026-01-10/demo",
                "ext": ".png",
                "content": '<font color="#789922">&gt;&gt;No.67837728</font><br />\n错饼续更',
            })
            h.add_reply({
                "id": 67838394,
                "title": "无标题",
                "name": "无名氏",
                "now": "2026-01-10(六)23:12:40",
                "user_hash": "Passer1",
                "content": "催更",
            })
            out = h.finish()
            self.assertTrue(os.path.exists(out))
            with open(out, "r", encoding="utf-8") as f:
                doc = f.read()
            self.assertIn("#ffffee", doc)
            self.assertIn("#f0e0d6", doc)
            self.assertIn('id="h-pager-top"', doc)
            self.assertIn('id="h-pager-bottom"', doc)
            self.assertIn('id="h-page-size"', doc)
            self.assertIn('<span class="h-quote">&gt;绿字引用</span>', doc)
            self.assertIn('<b class="h-dice-val">8</b><small class="h-dice-range">[1,10]</small>', doc)
            self.assertIn('<span class="h-hidden-text">隐藏剧透</span>', doc)
            self.assertIn('id="h-thread-data"', doc)
            self.assertIn('name="xdnmb-archive"', doc)
            self.assertIn('"is_po": true', doc)
            self.assertIn('"is_po": false', doc)
            self.assertIn('"img": "2026-01-10/demo"', doc)
            self.assertIn('href=\\"#no-67837728\\"', doc)
            self.assertNotIn("<script>alert(1)</script>", doc)

    def test_html_local_images_and_catalog_self_healing(self):
        fake_net = MagicMock()
        fake_resp = MagicMock()
        fake_resp.status_code = 200
        fake_resp.content = b"\x89PNG\r\n\x1a\nfakeimg"
        fake_net.get.return_value = fake_resp

        with tempfile.TemporaryDirectory() as tmp:
            # 1. 根目录导出一个本地图 HTML（带返回首页链接）
            h1 = HtmlExporter(
                "本地图测试串", 10001, "https://www.nmbxd1.com/t/10001",
                output_dir=tmp, mode="local", filename_suffix="_local", index_href="./index.html",
            )
            h1.plugin(fake_net)
            h1.set_main_post({
                "id": 10001, "title": "本地图测试串", "user_hash": "PO1",
                "img": "2026-12-04/pic1", "ext": ".png", "content": "主楼图",
            })
            p1 = h1.finish()
            self.assertTrue(os.path.exists(p1))
            local_img = os.path.join(tmp, "本地图测试串_local_files", "images", "2026-12-04_pic1.png")
            self.assertTrue(os.path.exists(local_img))
            with open(p1, "r", encoding="utf-8") as f:
                body1 = f.read()
            self.assertIn("← X岛离线书架", body1)
            self.assertIn("2026-12-04_pic1.png", body1)

            # 2. 子目录导出第二个在线图 HTML（模拟批量下载子目录）
            sub_dir = os.path.join(tmp, "订阅_2026-12-04")
            h2 = HtmlExporter(
                "子目录串", 10002, "https://www.nmbxd1.com/t/10002",
                output_dir=sub_dir, mode="online", index_href="../index.html",
            )
            h2.set_main_post({"id": 10002, "title": "子目录串", "user_hash": "PO2", "content": "子目录正文"})
            p2 = h2.finish()

            # 3. 首次重建离线书架应收录 2 串
            info = rebuild_html_catalog(tmp)
            self.assertEqual(info["count"], 2)
            self.assertTrue(os.path.exists(info["index_path"]))
            with open(info["catalog_path"], "r", encoding="utf-8") as f:
                cat_js = f.read()
            self.assertIn("本地图测试串", cat_js)
            self.assertIn("子目录串", cat_js)
            self.assertIn("订阅_2026-12-04", cat_js)

            # 4. 手动删除第二个 HTML 后再次重建，死链应自动消失（自愈）
            os.remove(p2)
            info2 = rebuild_html_catalog(tmp)
            self.assertEqual(info2["count"], 1)
            with open(info2["catalog_path"], "r", encoding="utf-8") as f:
                cat_js2 = f.read()
            self.assertNotIn("子目录串", cat_js2)

        parser = build_parser()
        args = parser.parse_args(["dl", "10001", "-f", "html_local", "--index"])
        self.assertTrue(args.index)
        idx_args = parser.parse_args(["index", "-o", ".tmp"])
        self.assertEqual(idx_args.cmd, "index")

    def test_archive_shelf_category_move_delete_and_security(self):
        fake_net = MagicMock()
        fake_resp = MagicMock()
        fake_resp.status_code = 200
        fake_resp.content = b"\x89PNG\r\n\x1a\nimgdata"
        fake_net.get.return_value = fake_resp

        with tempfile.TemporaryDirectory() as tmp:
            svc = DownloadService(ConfigStore("test_shelf", conf_path=tmp))
            html_dir = os.path.join(tmp, "html")
            h = HtmlExporter(
                "可搬家串", 20001, "https://www.nmbxd1.com/t/20001",
                output_dir=html_dir, mode="local",
            )
            h.plugin(fake_net)
            h.set_main_post({
                "id": 20001, "title": "可搬家串", "user_hash": "PO1",
                "img": "2026-12-04/move_pic", "ext": ".png", "content": "带图正文",
            })
            h.finish()

            # 1. 新建空分类，应立即可见
            created = svc.create_archive_category("安科", root_dir=tmp)
            self.assertEqual(created["category"], "安科")
            self.assertIn("安科", created["shelf"]["categories"])
            self.assertEqual(created["shelf"]["count"], 1)

            # 2. 移动带本地图串到“安科”，HTML 与 *_files 必须一起搬家
            rel_path = created["shelf"]["items"][0]["relPath"]
            moved = svc.move_archive_items([rel_path], "安科", root_dir=tmp)
            self.assertEqual(moved["moved"], 1)
            self.assertEqual(moved["shelf"]["items"][0]["group"], "安科")
            self.assertTrue(os.path.exists(os.path.join(tmp, "html", "安科", "可搬家串.html")))
            self.assertTrue(os.path.isdir(os.path.join(tmp, "html", "安科", "可搬家串_files")))
            self.assertFalse(os.path.exists(os.path.join(tmp, "html", "可搬家串.html")))

            # 3. 路径穿越攻击必须被拦截
            with self.assertRaises(ValueError):
                svc._safe_archive_path(tmp, "../../etc/passwd")

            # 4. 删除串时必须顺手清掉配套 *_files 孤儿目录
            new_rel = moved["shelf"]["items"][0]["relPath"]
            deleted = svc.delete_archive_items([new_rel], root_dir=tmp)
            self.assertEqual(deleted["deleted"], 1)
            self.assertEqual(deleted["shelf"]["count"], 0)
            self.assertFalse(os.path.exists(os.path.join(tmp, "html", "安科", "可搬家串_files")))

        client = TestClient(app)
        r_list = client.get("/api/archive/list")
        self.assertEqual(r_list.status_code, 200)
        self.assertIn("categories", r_list.json())

    def test_markdown_escape_angle_brackets_and_single_footer_hr(self):
        from src.exporter import Markdown

        with tempfile.TemporaryDirectory() as tmp:
            md = Markdown("测试串", "https://www.nmbxd1.com/t/69888796", mode="online", output_dir=tmp)
            md.add_cover("封面含 &lt;大成功&gt; 文本")
            md.add_text("正文含 &lt;test&gt; 和 <b>69</b><small>[1,100]</small>", "无标题")
            path = md.finish()

            with open(path, encoding="utf-8") as f:
                content = f.read()
            self.assertIn("&lt;大成功>", content)
            self.assertIn("&lt;test>", content)
            self.assertIn("69[1,100]", content)
            self.assertNotIn("<test>", content)
            self.assertNotIn("---\n\n\n\n---", content)
            self.assertEqual(content.count("\n---\n"), 2)

    def test_html_search_highlight_and_shelf_dedupe_markup(self):
        from src.exporter import HtmlExporter, rebuild_html_catalog

        with tempfile.TemporaryDirectory() as tmp:
            html_dir = os.path.join(tmp, "html")
            h = HtmlExporter(
                "高亮去重测试",
                777001,
                "https://www.nmbxd1.com/t/777001",
                output_dir=html_dir,
            )
            h.set_main_post({"id": 777001, "title": "高亮去重测试", "user_hash": "PO1", "now": "2026-12-04", "content": "主楼关键词测试"})
            h.add_reply({"id": 777002, "user_hash": "PO1", "now": "2026-12-04", "content": "回复关键词测试"})
            html_path = h.finish()
            with open(html_path, encoding="utf-8") as f:
                html_body = f.read()
            self.assertIn("mark.h-search-hl", html_body)
            self.assertIn("applySearchHighlight", html_body)

            cat = rebuild_html_catalog(tmp)
            with open(cat["index_path"], encoding="utf-8") as f:
                idx_body = f.read()
            self.assertIn('id="btn-dedupe"', idx_body)
            self.assertIn("dedupeLatest", idx_body)
            self.assertIn("older-toggle", idx_body)
            self.assertIn("mark.h-search-hl", idx_body)

    def test_custom_output_dir_service_api_and_cli(self):
        from fastapi.testclient import TestClient
        import app as app_module
        import cli
        from src.config import ConfigStore
        from src.service import DownloadService

        with tempfile.TemporaryDirectory() as tmp:
            conf = ConfigStore("test_out", conf_path=tmp)
            svc = DownloadService(conf=conf)
            self.assertEqual(svc.get_output_dir(), ".tmp")

            custom = os.path.join(tmp, "my_archive")
            saved = svc.save_output_dir(custom)
            self.assertEqual(saved, custom)
            self.assertTrue(os.path.isdir(custom))
            self.assertEqual(svc.get_output_dir(), custom)

            # 文件路径应被拒绝
            bad_file = os.path.join(tmp, "not_a_dir.txt")
            with open(bad_file, "w", encoding="utf-8") as f:
                f.write("x")
            with self.assertRaises(ValueError):
                svc.save_output_dir(bad_file)

            # 恢复默认
            self.assertEqual(svc.save_output_dir(""), ".tmp")

            # CLI 参数解析校验
            parser = cli.build_parser()
            a_show = parser.parse_args(["output", "show"])
            self.assertEqual((a_show.cmd, a_show.action), ("output", "show"))
            a_set = parser.parse_args(["output", "set", custom])
            self.assertEqual((a_set.cmd, a_set.action, a_set.path), ("output", "set", custom))
            a_dl = parser.parse_args(["dl", "69888796", "-f", "html"])
            self.assertEqual(a_dl.out, "")

            # FastAPI /api/output-dir 路由（隔离 service 实例不污染真实配置）
            orig_service = app_module.service
            try:
                app_module.service = svc
                client = TestClient(app_module.app)
                r1 = client.post("/api/output-dir", json={"output_dir": custom})
                self.assertEqual(r1.status_code, 200)
                self.assertEqual(r1.json()["output_dir"], custom)
                r2 = client.get("/api/state")
                self.assertEqual(r2.status_code, 200)
                self.assertEqual(r2.json()["output_dir"], custom)
            finally:
                app_module.service = orig_service

    def test_cache_status_force_refresh_and_local_image_skip_progress(self):
        import json
        from fastapi.testclient import TestClient
        import app as app_module
        import cli
        from src.api import Xdnmb
        from src.config import ConfigStore
        from src.exporter import HtmlExporter, Markdown
        from src.service import DownloadService

        with tempfile.TemporaryDirectory() as tmp:
            # 1. 缓存状态查询（含填额外 PO 自动切 all）
            cache_file = os.path.join(tmp, "555001_all.json")
            with open(cache_file, "w", encoding="utf-8") as f:
                json.dump([{"id": 555001, "Replies": [{"id": 1}, {"id": 2}]}, {"id": 555001, "Replies": [{"id": 3}]}], f)
            svc = DownloadService(ConfigStore("test_cache", conf_path=tmp))
            st_all = svc.get_cache_status("555001", mode="all", cache_dir=tmp)
            self.assertTrue(st_all["exists"])
            self.assertEqual(st_all["pages"], 2)
            self.assertEqual(st_all["replies"], 3)
            st_po = svc.get_cache_status("555001", mode="po", cache_dir=tmp)
            self.assertFalse(st_po["exists"])
            st_multi = svc.get_cache_status("555001", mode="po", extra_po_hashes="AbC123", cache_dir=tmp)
            self.assertTrue(st_multi["exists"])
            self.assertEqual(st_multi["mode"], "all")

            # 2. force_refresh=True 必须忽略旧缓存从第 1 页重拉
            called_pages = []
            def fake_all(tid, p):
                called_pages.append(p)
                if p == 1:
                    return {"id": tid, "Replies": [{"id": 99}]}
                return {"id": tid, "Replies": []}
            fake_all.__name__ = "all"

            client_api = Xdnmb("PHPSESSID=a; userhash=b")
            client_api.cache = MagicMock(return_value=[{"id": 555001, "Replies": [{"id": 1}]}])
            res_force = client_api.get_with_cache(555001, fake_all, force_refresh=True)
            self.assertEqual(called_pages[0], 1)
            self.assertEqual([r["id"] for r in res_force["Replies"]], [99])

            # 3. Markdown 本地图：已存在非空图必须跳过（零网络请求）
            fake_net = MagicMock()
            fake_resp = MagicMock()
            fake_resp.status_code = 200
            fake_resp.content = b"\x89PNG\r\n\x1a\nabc"
            fake_net.get.return_value = fake_resp

            pic_url = "https://image.nmb.best/image/2026-12-05/same_pic.png"
            m1 = Markdown("跳过图测试", "https://www.nmbxd1.com/t/555001", mode="local", output_dir=tmp)
            m1.plugin(fake_net)
            m1.add_text("楼1", "无标题", [pic_url])
            m1.finish()
            self.assertEqual(m1.img_stats["downloaded"], 1)
            self.assertEqual(fake_net.get.call_count, 1)

            m2 = Markdown("跳过图测试", "https://www.nmbxd1.com/t/555001", mode="local", output_dir=tmp)
            m2.plugin(fake_net)
            m2.add_text("楼1", "无标题", [pic_url])
            m2.finish()
            self.assertEqual(m2.img_stats["skipped"], 1)
            self.assertEqual(fake_net.get.call_count, 1)

            # 4. HTML 本地图进度回调（含跳过计数）
            events = []
            h = HtmlExporter("进度测试", 555001, "https://www.nmbxd1.com/t/555001", mode="local", output_dir=tmp)
            h.plugin(fake_net)
            h.set_main_post({"id": 555001, "img": "2026-12-05/p1", "ext": ".png", "content": "图1"})
            h.add_reply({"id": 555002, "img": "2026-12-05/p2", "ext": ".png", "content": "图2"})
            h.finish(progress_cb=lambda d, t, s, f: events.append((d, t, s, f)))
            self.assertEqual(len(events), 2)
            self.assertEqual(events[-1], (2, 2, 0, 0))

            # 5. CLI --force 与 FastAPI /api/cache-status
            parser = cli.build_parser()
            self.assertTrue(parser.parse_args(["dl", "555001", "--force"]).force)
            self.assertTrue(parser.parse_args(["sub", "dl", "--all", "--force"]).force)

            client = TestClient(app_module.app)
            r_cache = client.get("/api/cache-status", params={"thread_id": "555001", "mode": "all"})
            self.assertEqual(r_cache.status_code, 200)
            self.assertIn("exists", r_cache.json())


if __name__ == "__main__":
    unittest.main()
