import logging
import os


class Log:
    CRITICAL = 50
    FATAL = CRITICAL
    ERROR = 40
    WARNING = 30
    WARN = WARNING
    INFO = 20
    DEBUG = 10
    NOTSET = 0

    def __init__(self, name, log_level=INFO, log_path=".log") -> None:
        os.makedirs(log_path, exist_ok=True)
        self.LOG = logging.getLogger(name)
        self.LOG.setLevel(log_level)
        path = os.path.join(f"{log_path}", f"{name}.log")
        self.F = None
        if not self.LOG.handlers:
            self.F = logging.FileHandler(path, "a", encoding="utf-8")
            self.F.setFormatter(logging.Formatter("%(asctime)s:%(message)s"))
            self.LOG.addHandler(self.F)

    def info(self, msg, **kwargs):
        self.LOG.info(msg, **kwargs)

    def debug(self, msg, **kwargs):
        self.LOG.debug(msg, **kwargs)

    def warn(self, msg, **kwargs):
        self.LOG.warning(msg, **kwargs)

    def error(self, msg, **kwargs):
        self.LOG.error(msg, **kwargs)

    def critical(self, msg, **kwargs):
        self.LOG.critical(msg, **kwargs)

    def __del__(self):
        if getattr(self, "F", None) is not None:
            try:
                self.LOG.removeHandler(self.F)
                self.F.close()
            except Exception:
                pass

    warning = warn
    fatal = critical
