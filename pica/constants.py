"""哔咔（Picacomic）API 常量与签名材料。

签名机制与哔咔官方 Android App 一致（HMAC-SHA256），逆向参数来自公开的
MIT 项目 astrbot_plugin_pica（作者 huashuiyue07）与更早的 zhenxun_plugin_pica
（作者 CCYellowStar2），2026-12 实测仍然有效。
"""

BASE_URL = "https://picaapi.picacomic.com"

# ---- 签名密钥（App 逆向得到）----
NONCE = "b1ab87b4800d4d4590a11701b8551afa"
API_KEY = "C69BAF41DA5ABD1FFEDC6D2FEA56B"
SECRET_KEY = r"~d}$Q7$eIni=V)9\RK/P.RM4;9[7|@/CA}b~OW!3?EV`:<>M7pddUBL5n|0/*Cn"

# ---- 请求头常量（与 App 一致，缺一不可）----
APP_VERSION = "2.2.1.2.3.3"
APP_UUID = "defaultUuid"
APP_PLATFORM = "android"
APP_BUILD_VERSION = "44"
APP_CHANNEL = "2"
USER_AGENT = "okhttp/3.8.1"
ACCEPT_JSON = "application/vnd.picacomic.com.v1+json"

# ---- 认证错误码（API 返回的 error 字段是字符串，统一按字符串匹配）----
AUTH_ERROR_CODES = {"401", "1005", "1008"}
