import configparser
import os
import time
import traceback
from .log import Log

_logger = Log("Conf", log_level=30)


class ConfigStore:
    def __init__(self, name="Xdnmb", conf_path=".log"):
        os.makedirs(conf_path, exist_ok=True)
        # 禁用 % 插值，彻底避免 Cookie / URL 中的 % 字符触发异常
        self.CONF = configparser.ConfigParser(interpolation=None)
        self.F = os.path.join(f"{conf_path}", f"{name}.ini")
        if os.path.exists(self.F):
            try:
                self.CONF.read(self.F, encoding="utf-8")
            except Exception:
                try:
                    with open(self.F, "r", encoding="utf-8", errors="replace") as f:
                        item = f.read()
                except Exception:
                    item = "<unreadable>"
                _logger.error(f"[CONF][ERROR]:\t{self.F}\n{item}\n{traceback.format_exc()}")
                self.CONF = configparser.ConfigParser(interpolation=None)
                self.save()

    def add(self, sec, key, item):
        try:
            self.CONF.set(sec, key, str(item))
        except configparser.NoSectionError as err:
            self.CONF.add_section(err.section)
            self.CONF.set(sec, key, str(item))
        self.add_time(sec)

    def add_time(self, sec):
        self.CONF.set(sec, "time", time.asctime(time.localtime(time.time())))

    def remove(self, sec, key):
        try:
            return self.CONF.remove_option(sec, key)
        except configparser.NoSectionError:
            return False

    def load(self, sec, key):
        try:
            return self.CONF.get(sec, key), self.load_time(sec)
        except (configparser.NoSectionError, configparser.NoOptionError):
            return False, False

    def load_time(self, sec):
        try:
            return self.CONF.get(sec, "time")
        except (configparser.NoSectionError, configparser.NoOptionError):
            return ""

    def save(self):
        with open(self.F, "w", encoding="utf-8") as f:
            self.CONF.write(f)

    def get_output_dir(self, default=".tmp"):
        val, _ = self.load("Settings", "output_dir")
        if isinstance(val, str) and val.strip():
            return val.strip()
        return default

    def set_output_dir(self, path):
        cleaned = str(path or "").strip()
        if not cleaned:
            cleaned = ".tmp"
        self.add("Settings", "output_dir", cleaned)
        self.save()
        return cleaned
