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
from src.exporter import Epub, Markdown, TXT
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
                fake_client.get_with_cache.assert_called_once_with(67837728, fake_client.all)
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


if __name__ == "__main__":
    unittest.main()
