import time
from urllib.parse import urlparse
import requests
from .log import Log

DEFAULT_HEADERS = {
    "user-agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    ),
    "sec-ch-ua": '"Not_A Brand";v="8", "Chromium";v="120", "Microsoft Edge";v="120"',
    "sec-ch-ua-mobile": "?0",
    "sec-ch-ua-platform": '"Windows"',
    "sec-fetch-dest": "empty",
    "sec-fetch-mode": "cors",
    "sec-fetch-site": "same-site",
    "dnt": "1",
    "accept": "application/json, text/plain, */*",
    "accept-language": "zh-CN,zh;q=0.9,en;q=0.8",
}


class Header:
    @staticmethod
    def addheader(base: dict, override: dict):
        merged = base.copy()
        merged.update(override)
        return merged


class Network:
    def __init__(
        self,
        hostTips: dict = None,
        log_path=".log",
        log_level=20,
        proxies=None,
        timeout=30,
        max_retries=3,
    ) -> None:
        self.LOG = Log("Network", log_level=log_level, log_path=log_path)
        self.s = requests.Session()
        self.s.trust_env = True
        if proxies is not None:
            self.s.proxies.update(proxies)
        self.table = hostTips if hostTips is not None else {}
        self.timeout = timeout
        self.max_retries = max_retries
        self.default_headers = DEFAULT_HEADERS.copy()

    def _build_headers(self, headers=False, noDefaultHeader=False, changeDefaultHeader=False):
        if headers:
            h = dict(headers) if noDefaultHeader else Header.addheader(self.default_headers, headers)
        else:
            h = self.default_headers.copy()
        if changeDefaultHeader:
            self.default_headers = h.copy()
        return h

    def _resolve_url_and_host(self, url, h, verify):
        domain = urlparse(url).netloc
        conf = self.table.get(domain) if isinstance(self.table, dict) else None
        if isinstance(conf, dict) and conf.get("ip"):
            url = url.replace(domain, conf["ip"], 1)
            h["host"] = domain
            verify = False
        return url, domain, verify

    RETRY_GET_STATUS = {429, 500, 502, 503, 504}
    RETRY_POST_STATUS = {429, 502, 503, 504}

    @staticmethod
    def _retry_delay(attempt: int, resp=None) -> float:
        if resp is not None:
            ra = resp.headers.get("Retry-After") if hasattr(resp, "headers") else None
            if ra and str(ra).strip().isdigit():
                return min(float(int(str(ra).strip())), 10.0)
        return float(attempt + 1)

    def get(self, url, headers=False, noDefaultHeader=False, changeDefaultHeader=False, verify=True, **kwargs):
        h = self._build_headers(headers, noDefaultHeader, changeDefaultHeader)
        url, domain, verify = self._resolve_url_and_host(url, h, verify)
        kwargs.setdefault("timeout", self.timeout)

        last_exc = None
        for attempt in range(self.max_retries):
            try:
                r = self.s.get(url, headers=h, verify=verify, **kwargs)
                if r.status_code in self.RETRY_GET_STATUS and attempt < self.max_retries - 1:
                    delay = self._retry_delay(attempt, r)
                    self.LOG.warn(f"[GET][RETRY]\t{r.status_code}\t{r.url}\t{domain}\tsleep={delay}s")
                    time.sleep(delay)
                    continue
                self.LOG.info(f"[GET][INFO]\t{r.status_code}\t{r.url}\t{domain}")
                return r
            except Exception as e:
                last_exc = e
                if attempt < self.max_retries - 1:
                    time.sleep(attempt + 1)
                else:
                    self.LOG.error(f"[GET][ERROR]\t{url}\t{domain}\t{e}")
        raise last_exc

    def post(
        self,
        url,
        data=False,
        json=None,
        headers=False,
        noDefaultHeader=False,
        changeDefaultHeader=False,
        verify=True,
        **kwargs,
    ):
        h = self._build_headers(headers, noDefaultHeader, changeDefaultHeader)
        url, domain, verify = self._resolve_url_and_host(url, h, verify)
        kwargs.setdefault("timeout", self.timeout)

        last_exc = None
        for attempt in range(self.max_retries):
            try:
                if data is False:
                    r = self.s.post(url, json=json, headers=h, verify=verify, **kwargs)
                else:
                    r = self.s.post(url, data=data, headers=h, verify=verify, **kwargs)
                if r.status_code in self.RETRY_POST_STATUS and attempt < self.max_retries - 1:
                    delay = self._retry_delay(attempt, r)
                    self.LOG.warn(f"[POST][RETRY]\t{r.status_code}\t{r.url}\t{domain}\tsleep={delay}s")
                    time.sleep(delay)
                    continue
                self.LOG.info(f"[POST][INFO]\t{r.status_code}\t{r.url}\t{domain}")
                return r
            except Exception as e:
                last_exc = e
                if attempt < self.max_retries - 1:
                    time.sleep(attempt + 1)
                else:
                    self.LOG.error(f"[POST][ERROR]\t{url}\t{domain}\t{e}")
        raise last_exc

    def changeHeader(self, header, noDefaultHeader=False):
        return self._build_headers(header, noDefaultHeader, changeDefaultHeader=True)
