from html import unescape as html_unescape
import json
import os
import re


class ContentFilter:
    """内容过滤器（支持自定义无意义词汇持久化与忽略大小写匹配）"""

    DEFAULT_MEANINGLESS_WORDS = [
        "jmjp", "集美交配", "姐妹交配", "fy", "插眼", "好串我住",
        "mark", "码一下", "码了", "彩虹女人手", "沙发", "dd", "已阅", "好耶",
    ]

    MEANINGLESS_WORDS = list(DEFAULT_MEANINGLESS_WORDS)
    WORDS_STORAGE_PATH = os.path.join(".log", "meaningless_words.json")

    def __init__(self, words_path=None):
        if words_path is not None:
            self.WORDS_STORAGE_PATH = words_path
        self.load_words(self.WORDS_STORAGE_PATH)

    @classmethod
    def load_words(cls, path=None):
        target = path or cls.WORDS_STORAGE_PATH
        if os.path.exists(target):
            try:
                with open(target, "r", encoding="utf-8") as f:
                    loaded = json.load(f)
                if isinstance(loaded, list):
                    cls.MEANINGLESS_WORDS = [str(w).strip() for w in loaded if str(w).strip()]
                    return cls.MEANINGLESS_WORDS.copy()
            except Exception:
                pass
        return cls.MEANINGLESS_WORDS.copy()

    @classmethod
    def save_words(cls, words, path=None):
        cleaned = [str(w).strip() for w in words if str(w).strip()]
        cls.MEANINGLESS_WORDS = cleaned
        target = path or cls.WORDS_STORAGE_PATH
        parent = os.path.dirname(target)
        if parent:
            os.makedirs(parent, exist_ok=True)
        with open(target, "w", encoding="utf-8") as f:
            json.dump(cleaned, f, ensure_ascii=False, indent=2)
        return cls.MEANINGLESS_WORDS.copy()

    @classmethod
    def reset_words(cls, path=None):
        return cls.save_words(cls.DEFAULT_MEANINGLESS_WORDS, path=path)

    def normalize_text(self, text):
        text = re.sub(r"<br\s*/?>", "", str(text or ""), flags=re.IGNORECASE)
        text = re.sub(r"<[^>]+>", "", text)
        text = html_unescape(text)
        return re.sub(r"\s+", "", text)

    def is_short_reply(self, reply, max_length=25):
        content = self.normalize_text(reply.get("content", ""))
        has_image = bool(reply.get("img", ""))
        return len(content) <= max_length and not has_image

    def is_meaningless(self, reply):
        if reply.get("img"):
            return False
        content = self.normalize_text(reply.get("content", "")).lower()
        word_set = {w.lower() for w in self.MEANINGLESS_WORDS}
        return content in word_set

    def filter_auto(self, replies, max_length=25):
        filtered, removed = [], []
        for r in replies:
            (removed if self.is_short_reply(r, max_length) else filtered).append(r)
        return filtered, {
            "mode": "auto",
            "total": len(replies),
            "filtered": len(removed),
            "remaining": len(filtered),
            "removed": removed,
        }

    def filter_smart(self, replies):
        filtered, removed = [], []
        for r in replies:
            (removed if self.is_meaningless(r) else filtered).append(r)
        return filtered, {
            "mode": "smart",
            "total": len(replies),
            "filtered": len(removed),
            "remaining": len(filtered),
            "removed": removed,
        }

    def get_filter_candidates(self, replies, max_length=25):
        candidates = []
        for idx, r in enumerate(replies):
            is_short = self.is_short_reply(r, max_length)
            is_meaningless = self.is_meaningless(r)
            if is_short or is_meaningless:
                candidates.append({
                    "index": idx,
                    "reply": r,
                    "reason": "short" if is_short else "meaningless",
                })
        return candidates

    @staticmethod
    def get_meaningless_words():
        return ContentFilter.MEANINGLESS_WORDS.copy()
