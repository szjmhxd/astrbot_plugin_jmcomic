"""哔咔 API 同步客户端。

只用标准库（urllib），不引入额外依赖：签名、登录、搜索、详情、章节、
图片下载都在「下载线程」里同步执行，由 main 丢进 asyncio.to_thread。
"""

from __future__ import annotations

import hashlib
import hmac
import json
import time
import urllib.error
import urllib.request
from urllib.parse import quote, urlsplit

from .constants import (
    ACCEPT_JSON,
    API_KEY,
    APP_BUILD_VERSION,
    APP_CHANNEL,
    APP_PLATFORM,
    APP_UUID,
    APP_VERSION,
    AUTH_ERROR_CODES,
    BASE_URL,
    NONCE,
    SECRET_KEY,
    USER_AGENT,
)


class PicaError(RuntimeError):
    """可直接展示给用户的哔咔业务错误。"""


class PicaAuthError(PicaError):
    """登录失效 / 账号密码错误。"""


def sign_request(method: str, path: str, ts: str) -> str:
    """计算 HMAC-SHA256 签名。

    ``path`` 必须去掉前导斜杠（带斜杠时哔咔会返回假的 ``{"code":200}`` 空响应）。
    """
    raw = f"{path}{ts}{NONCE}{method.upper()}{API_KEY}".lower()
    return hmac.new(SECRET_KEY.encode(), raw.encode(), hashlib.sha256).hexdigest()


def build_headers(method: str, path: str, ts: str, token: str | None = None) -> dict[str, str]:
    """构造一次请求的完整请求头。"""
    headers = {
        "api-key": API_KEY,
        "accept": ACCEPT_JSON,
        "app-channel": APP_CHANNEL,
        "time": ts,
        "nonce": NONCE,
        "signature": sign_request(method, path, ts),
        "app-version": APP_VERSION,
        "app-uuid": APP_UUID,
        "app-platform": APP_PLATFORM,
        "app-build-version": APP_BUILD_VERSION,
        "Content-Type": "application/json; charset=UTF-8",
        "User-Agent": USER_AGENT,
        "image-quality": "original",
    }
    if token:
        headers["authorization"] = token
    return headers


def _clamp(value: object, default: int, low: int, high: int) -> int:
    try:
        number = int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return default
    return max(low, min(number, high))


class PicaClient:
    """哔咔 API 客户端（同步）。"""

    def __init__(
        self,
        *,
        proxy_url: str = "",
        timeout: int = 20,
        retries: int = 3,
    ) -> None:
        self.proxy_url = (proxy_url or "").strip()
        self.timeout = _clamp(timeout, 20, 5, 120)
        self.retries = _clamp(retries, 3, 1, 10)
        self._opener = None

    # ------------------------------------------------------------------
    # 底层请求
    # ------------------------------------------------------------------

    def _get_opener(self):
        if self._opener is not None:
            return self._opener
        if self.proxy_url:
            scheme = urlsplit(self.proxy_url).scheme.lower()
            if scheme not in ("http", "https"):
                raise PicaError(
                    "哔咔代理只支持 http:// 形式的地址（例如 http://192.168.1.10:7890），"
                    "不支持 socks。"
                )
            handler = urllib.request.ProxyHandler({"http": self.proxy_url, "https": self.proxy_url})
            self._opener = urllib.request.build_opener(handler)
        else:
            # 不传 ProxyHandler 时 urllib 会沿用环境变量里的 HTTP(S)_PROXY
            self._opener = urllib.request.build_opener()
        return self._opener

    def _request(
        self,
        method: str,
        path: str,
        data: dict | None = None,
        token: str | None = None,
    ) -> dict:
        clean_path = path.lstrip("/")
        url = f"{BASE_URL}/{clean_path}"
        body = json.dumps(data).encode("utf-8") if data is not None else None
        opener = self._get_opener()

        status = 0
        text = ""
        last_network_error: Exception | None = None
        for attempt in range(self.retries):
            ts = str(int(time.time()))
            headers = build_headers(method, clean_path, ts, token)
            req = urllib.request.Request(url, data=body, headers=headers, method=method)
            try:
                with opener.open(req, timeout=self.timeout) as resp:
                    status = int(resp.status)
                    text = resp.read().decode("utf-8", "replace")
            except urllib.error.HTTPError as exc:
                status = int(exc.code)
                try:
                    text = exc.read().decode("utf-8", "replace")
                except Exception:
                    text = ""
            except (urllib.error.URLError, OSError, TimeoutError) as exc:
                last_network_error = exc
                if attempt + 1 < self.retries:
                    time.sleep(0.5 * (attempt + 1))
                    continue
                reason = " ".join(str(exc).split())[:120]
                raise PicaError(
                    f"无法连接哔咔服务器（picaapi.picacomic.com）：{reason}。"
                    "请检查网络，或在插件配置的「哔咔 → 代理地址」填可用代理。"
                ) from exc

            if (status >= 500 or status == 429) and attempt + 1 < self.retries:
                time.sleep(0.5 * (attempt + 1))
                continue
            break

        if last_network_error is not None and not text:
            raise PicaError("无法连接哔咔服务器，请稍后重试或检查网络。")

        try:
            result = json.loads(text)
        except (ValueError, TypeError) as exc:
            raise PicaError(f"哔咔返回了异常响应（HTTP {status}），请稍后重试。") from exc
        if not isinstance(result, dict):
            raise PicaError(f"哔咔返回了异常响应（HTTP {status}）。")

        code = result.get("code", -1)
        if code != 200:
            message = str(result.get("message") or "未知错误")
            error = str(result.get("error") or "").strip()
            if status == 401 or error in AUTH_ERROR_CODES:
                raise PicaAuthError(f"哔咔登录失效或账号密码错误（{message}）")
            if status == 400 and "banned" in text.lower():
                raise PicaError("该内容已被哔咔平台封禁。")
            detail = f"：{message}" if message else ""
            raise PicaError(f"哔咔接口返回错误（HTTP {status}）{detail}")
        return result

    def _download_image(self, url: str, token: str | None) -> bytes:
        safe_url = quote(url, safe=":/?&=%#+@!$'()*,;~")
        opener = self._get_opener()
        last_error: Exception | None = None
        for attempt in range(self.retries):
            headers = {"User-Agent": USER_AGENT, "accept": "image/*"}
            if token:
                headers["authorization"] = token
            req = urllib.request.Request(safe_url, headers=headers, method="GET")
            try:
                with opener.open(req, timeout=max(self.timeout, 30)) as resp:
                    data = resp.read()
                if not data:
                    raise PicaError("哔咔图片下载为空。")
                return data
            except urllib.error.HTTPError as exc:
                if exc.code == 401:
                    raise PicaAuthError("哔咔图片下载认证失败，登录态可能已失效。") from exc
                if (exc.code >= 500 or exc.code == 429) and attempt + 1 < self.retries:
                    time.sleep(0.5 * (attempt + 1))
                    continue
                raise PicaError(f"哔咔图片下载失败（HTTP {exc.code}）。") from exc
            except (urllib.error.URLError, OSError, TimeoutError) as exc:
                last_error = exc
                if attempt + 1 < self.retries:
                    time.sleep(0.5 * (attempt + 1))
                    continue
                break
        reason = " ".join(str(last_error).split())[:100] if last_error else "未知原因"
        raise PicaError(f"哔咔图片下载失败：{reason}")

    # ------------------------------------------------------------------
    # API
    # ------------------------------------------------------------------

    def login(self, email: str, password: str) -> str:
        if not (email or "").strip() or not (password or ""):
            raise PicaError("尚未配置哔咔账号：请在插件配置的「哔咔」分组填写账号邮箱和密码。")
        result = self._request("POST", "/auth/sign-in", data={"email": email, "password": password})
        token = (result.get("data") or {}).get("token")
        if not token:
            raise PicaError("哔咔登录失败：响应里没有 token。")
        return str(token)

    def search(self, keyword: str, page: int = 1, token: str | None = None) -> dict:
        result = self._request(
            "POST",
            f"/comics/advanced-search?page={max(1, int(page))}",
            data={"categories": [], "keyword": keyword, "sort": "ua"},
            token=token,
        )
        comics = (result.get("data") or {}).get("comics") or {}
        return comics if isinstance(comics, dict) else {}

    def comic_info(self, comic_id: str, token: str | None = None) -> dict:
        result = self._request("GET", f"/comics/{comic_id}", token=token)
        comic = (result.get("data") or {}).get("comic") or {}
        return comic if isinstance(comic, dict) else {}

    def episodes(self, comic_id: str, page: int = 1, token: str | None = None) -> dict:
        result = self._request(
            "GET", f"/comics/{comic_id}/eps?page={max(1, int(page))}", token=token
        )
        eps = (result.get("data") or {}).get("eps") or {}
        return eps if isinstance(eps, dict) else {}

    def episodes_all(self, comic_id: str, token: str | None = None) -> list[dict]:
        """拉取全部章节（自动翻页）。"""
        docs: list[dict] = []
        page = 1
        while page <= 200:
            eps = self.episodes(comic_id, page, token)
            page_docs = eps.get("docs") or []
            docs.extend(item for item in page_docs if isinstance(item, dict))
            total_pages = int(eps.get("pages") or 1)
            total = int(eps.get("total") or 0)
            if not page_docs or page >= total_pages or (total and len(docs) >= total):
                break
            page += 1
        return docs

    def pages(self, comic_id: str, order: int, page: int = 1, token: str | None = None) -> dict:
        result = self._request(
            "GET",
            f"/comics/{comic_id}/order/{int(order)}/pages?page={max(1, int(page))}",
            token=token,
        )
        pages = (result.get("data") or {}).get("pages") or {}
        return pages if isinstance(pages, dict) else {}

    def episode_pages_all(self, comic_id: str, order: int, token: str | None = None) -> list[dict]:
        """拉取某章节的全部图片条目（自动翻页）。"""
        docs: list[dict] = []
        page = 1
        while page <= 500:
            info = self.pages(comic_id, order, page, token)
            page_docs = info.get("docs") or []
            docs.extend(item for item in page_docs if isinstance(item, dict))
            total_pages = int(info.get("pages") or 1)
            if not page_docs or page >= total_pages:
                break
            page += 1
        return docs

    def download_image(self, url: str, token: str | None = None) -> bytes:
        return self._download_image(url, token)
