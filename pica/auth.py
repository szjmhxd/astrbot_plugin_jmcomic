"""哔咔登录态管理：登录换 token、内存/文件缓存、失效后重登一次。"""

from __future__ import annotations

import base64
import json
import os
import threading
import time
from pathlib import Path

from .client import PicaAuthError, PicaError

# 同进程内的 token 缓存：str(token_file) -> (account, token, expire_at)
_CACHE_LOCK = threading.Lock()
_TOKEN_CACHE: dict[str, tuple[str, str, float]] = {}

# JWT 剩余有效期不足该秒数时提前重新登录
_EXPIRE_MARGIN = 60.0


def parse_token_expire(token: str) -> float:
    """从 JWT 的 exp 字段解析过期时间（秒）；解析失败返回 0。"""
    try:
        payload = str(token).split(".")[1]
        payload += "=" * (-len(payload) % 4)
        data = json.loads(base64.urlsafe_b64decode(payload.encode("ascii")))
        exp = float(data.get("exp") or 0)
        if exp > 1e12:  # 毫秒时间戳
            exp /= 1000.0
        return exp
    except Exception:
        return 0.0


class PicaAuth:
    """单账号 token 管理器；密码只留在内存，不落盘、不写日志。"""

    def __init__(
        self,
        client,
        token_dir: Path,
        account: str,
        password: str,
    ) -> None:
        self.client = client
        self.token_file = Path(token_dir) / "pica_token.json"
        self.account = (account or "").strip()
        self.password = password or ""

    @property
    def configured(self) -> bool:
        return bool(self.account and self.password)

    def _cache_key(self) -> str:
        try:
            return str(self.token_file.resolve())
        except OSError:
            return str(self.token_file)

    @staticmethod
    def _is_valid(account: str, token: str, expire_at: float, expect: str) -> bool:
        return bool(token) and account == expect and float(expire_at) - time.time() > _EXPIRE_MARGIN

    def _read_file(self) -> dict | None:
        try:
            data = json.loads(self.token_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return data if isinstance(data, dict) else None

    def _write_file(self, token: str, expire_at: float) -> None:
        payload = {"account": self.account, "token": token, "expire_at": expire_at}
        try:
            self.token_file.parent.mkdir(parents=True, exist_ok=True)
            self.token_file.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            try:
                os.chmod(self.token_file, 0o600)
            except OSError:
                pass
        except OSError:
            # 写不了缓存不影响本次使用
            pass

    def get_token(self, force: bool = False) -> str:
        if not self.configured:
            raise PicaError("尚未配置哔咔账号：请在插件配置的「哔咔」分组填写账号邮箱和密码。")
        key = self._cache_key()
        with _CACHE_LOCK:
            if not force:
                cached = _TOKEN_CACHE.get(key)
                if cached and self._is_valid(*cached, self.account):
                    return cached[1]
                data = self._read_file()
                if data:
                    token = str(data.get("token") or "")
                    expire_at = float(data.get("expire_at") or 0)
                    if self._is_valid(
                        str(data.get("account") or ""), token, expire_at, self.account
                    ):
                        _TOKEN_CACHE[key] = (self.account, token, expire_at)
                        return token

            token = self.client.login(self.account, self.password)
            expire_at = parse_token_expire(token) or (time.time() + 6 * 86400)
            self._write_file(token, expire_at)
            _TOKEN_CACHE[key] = (self.account, token, expire_at)
            return token

    def relogin(self) -> str:
        """强制重新登录（原 token 失效时调用）。"""
        return self.get_token(force=True)


# 便于单测清理进程内缓存
def clear_token_cache() -> None:
    with _CACHE_LOCK:
        _TOKEN_CACHE.clear()


__all__ = ["PicaAuth", "PicaAuthError", "clear_token_cache", "parse_token_expire"]
