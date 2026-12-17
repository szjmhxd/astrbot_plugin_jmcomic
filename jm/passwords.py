"""密码生成：固定密码、随机密码、开放 API 句子、当天日期星期。

不导入 AstrBot；网络请求使用标准库 ``urllib``，只在下载线程里调用，不阻塞事件循环。
日志里绝不输出生成的密码原文。
"""

from __future__ import annotations

import json
import secrets
import string
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

DEFAULT_SENTENCE_API = "https://v1.hitokoto.cn/?encode=text&charset=utf-8"
DEFAULT_SYMBOL_CHARS = "!@#$%^&*"

COMMON_HANZI = (
    "的一是在不了有和人这中大为上个国我以要他时来用们生到作地于出就分对成会可主发年动同工也能下过子说产种"
    "面而方后多定行学法所民得经十三之进着等部度家电力里如水化高自二理起小物现实加量都两体制机当使点从业本"
    "去把性好应开它合还因由其些然前外天政四日那社义事平形相全表间样与关各重新线内数正心反你明看原又么利比"
    "或但质气第向道命此变条只没结解问意建月公无系军很情者最立代想已通并提直题党程展五果料象员革位入常文总"
    "次品式活设及管特件长求老头基资边流路级少图山统接知较将组见计别她手角期根论运农指几九区强放决西被干做"
    "必战先回则任取据处队南给色光门即保治北造百规热领七海口东导器压志世金增争济阶油思术极交受联什认六共权"
    "收证改清己美再采转更单风切打白教速花带安场身车例真务具万每目至达走积示议声报斗完类八离华名确才科张信"
    "马节话米整空元况今集温传土许步群广石记需段研界拉林律叫且究观越织装影算低持音众书布复容儿须际商非验连"
    "断深难近矿千周委素技备半办青省列习响约支般史感劳便团往酸历市克何除消构府称太准精值号率族维划选标写存"
    "候毛亲快效斯院查江型眼王按格养易置派层片始却专状育厂京识适属圆包火住调满县局照参红细引听该铁价严龙飞"
)

QIANZIWEN = (
    "天地玄黄宇宙洪荒日月盈昃辰宿列张寒来暑往秋收冬藏闰余成岁律吕调阳云腾致雨露结为霜金生丽水玉出昆冈"
    "剑号巨阙珠称夜光果珍李柰菜重芥姜海咸河淡鳞潜羽翔龙师火帝鸟官人皇始制文字乃服衣裳推位让国有虞陶唐"
    "吊民伐罪周发殷汤坐朝问道垂拱平章爱育黎首臣伏戎羌遐迩一体率宾归王鸣凤在竹白驹食场化被草木赖及万方"
    "盖此身发四大五常恭惟鞠养岂敢毁伤女慕贞洁男效才良知过必改得能莫忘罔谈彼短靡恃己长信使可覆器欲难量"
    "墨悲丝染诗赞羔羊景行维贤克念作圣德建名立形端表正空谷传声虚堂习听祸因恶积福缘善庆尺璧非宝寸阴是竞"
    "资父事君曰严与敬孝当竭力忠则尽命临深履薄夙兴温凊似兰斯馨如松之盛川流不息渊澄取映容止若思言辞安定"
    "笃初诚美慎终宜令荣业所基籍甚无竟学优登仕摄职从政存以甘棠去而益咏乐殊贵贱礼别尊卑上和下睦夫唱妇随"
    "外受傅训入奉母仪诸姑伯叔犹子比儿孔怀兄弟同气连枝交友投分切磨箴规仁慈隐恻造次弗离节义廉退颠沛匪亏"
    "性静情逸心动神疲守真志满逐物意移坚持雅操好爵自縻都邑华夏东西二京背邙面洛浮渭据泾宫殿盘郁楼观飞惊"
)

BAIJIAXING = (
    "赵钱孙李周吴郑王冯陈褚卫蒋沈韩杨朱秦尤许何吕施张孔曹严华金魏陶姜戚谢邹喻柏水窦章云苏潘葛奚范彭郎"
    "鲁韦昌马苗凤花方俞任袁柳酆鲍史唐费廉岑薛雷贺倪汤滕殷罗毕郝邬安常乐于时傅皮卞齐康伍余元卜顾孟平黄"
    "和穆萧尹姚邵湛汪祁毛禹狄米贝明臧计伏成戴谈宋茅庞熊纪舒屈项祝董梁杜阮蓝闵席季麻强贾路娄危江童颜郭"
    "梅盛林刁钟徐邱骆高夏蔡田樊胡凌霍虞万支柯昝管卢莫经房裘缪干解应宗丁宣贲邓郁单杭洪包诸左石崔吉钮龚"
    "程嵇邢滑裴陆荣翁荀羊於惠甄曲家封芮羿储靳汲邴糜松井段富巫乌焦巴弓牧隗山谷车侯宓蓬全郗班仰秋仲伊宫"
    "宁仇栾暴甘钭厉戎祖武符刘景詹束龙叶幸司韶郜黎蓟薄印宿白怀蒲邰从鄂索咸籍赖卓蔺屠蒙池乔阴郁胥能苍双"
    "闻莘党翟谭贡劳逄姬申扶堵冉宰郦雍却璩桑桂濮牛寿通边扈燕冀郏浦尚农温别庄晏柴瞿阎充慕连茹习宦艾鱼容"
    "向古易慎戈廖庾终暨居衡步都耿满弘匡国文寇广禄阙东欧殳沃利蔚越夔隆师巩厍聂晁勾敖融冷訾辛阚那简饶空"
    "曾毋沙乜养鞠须丰巢关蒯相查后荆红游竺权逯盖益桓公"
)

# 选项值（与 _conf_schema.json 保持一致）→ 内置汉字池
CHINESE_SOURCES: dict[str, str] = {
    "常用汉字": COMMON_HANZI,
    "千字文": QIANZIWEN,
    "百家姓": BAIJIAXING,
}

# 密码来源选项与兼容别名
SOURCE_FIXED = "固定密码"
SOURCE_RANDOM = "随机生成"
SOURCE_SENTENCE = "开放 API 句子"
SOURCE_DATE = "当天日期星期"

_DATE_DEFAULT_FORMAT = "{date}{weekday}"
_WEEKDAYS = ("星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日")


@dataclass(slots=True)
class PasswordResult:
    """生成结果：密码原文（只用于发给用户，不写日志）+ 实际来源。"""

    password: str
    source: str


class PasswordError(RuntimeError):
    """密码无法生成（调用方通常回退到随机密码）。"""


def _normalize_source(value: Any) -> str:
    text = str(value or "").strip()
    lowered = text.lower()
    if text in (SOURCE_FIXED, SOURCE_RANDOM, SOURCE_SENTENCE, SOURCE_DATE):
        return text
    if lowered in ("fixed", "fixed_password", "固定"):
        return SOURCE_FIXED
    if lowered in ("sentence", "api", "sentence_api", "句子", "句子api"):
        return SOURCE_SENTENCE
    if lowered in ("date", "today", "datetime", "日期", "日期星期"):
        return SOURCE_DATE
    return SOURCE_RANDOM


def chinese_pool(source: str, custom: str = "") -> str:
    """按配置取汉字字符池；自定义为空或异常时回退到常用汉字。"""
    key = str(source or "").strip()
    if key == "自定义":
        chars = "".join(dict.fromkeys(ch for ch in str(custom or "") if not ch.isspace()))
        if chars:
            return chars
        key = "常用汉字"
    return CHINESE_SOURCES.get(key, COMMON_HANZI)


def _visible_chars(raw: str) -> str:
    return "".join(dict.fromkeys(ch for ch in str(raw or "") if not ch.isspace()))


def random_password(
    *,
    length: int = 12,
    digits: bool = True,
    lowercase: bool = True,
    uppercase: bool = True,
    symbols: bool = True,
    chinese: bool = False,
    symbol_chars: str = DEFAULT_SYMBOL_CHARS,
    chinese_source: str = "常用汉字",
    chinese_custom_chars: str = "",
    rng: Any = None,
) -> str:
    """按字符类别生成随机密码。

    每个开启的类别至少出现一次（长度不足时尽量覆盖），其余位置从合并字符池随机取，
    最后整体打乱顺序。所有类别都关闭时回退到数字+小写字母。
    """
    choose = rng.choice if rng is not None else secrets.choice
    shuffle = rng.shuffle if rng is not None else secrets.SystemRandom().shuffle
    try:
        size = max(1, min(int(length), 128))
    except (TypeError, ValueError):
        size = 12

    pools: list[str] = []
    if digits:
        pools.append(string.digits)
    if lowercase:
        pools.append(string.ascii_lowercase)
    if uppercase:
        pools.append(string.ascii_uppercase)
    if symbols:
        chars = _visible_chars(symbol_chars) or DEFAULT_SYMBOL_CHARS
        pools.append(chars)
    if chinese:
        pools.append(chinese_pool(chinese_source, chinese_custom_chars))
    if not pools:
        pools = [string.digits, string.ascii_lowercase]

    combined = "".join(pools)
    required = list(pools)
    shuffle(required)
    result: list[str] = []
    for pool in required:
        if len(result) >= size:
            break
        result.append(choose(pool))
    while len(result) < size:
        result.append(choose(combined))
    shuffle(result)
    return "".join(result)


def date_password(template: str = _DATE_DEFAULT_FORMAT, now: datetime | None = None) -> str:
    """按模板生成当天日期/星期密码。

    支持占位符：``{yyyy}`` ``{yy}`` ``{mm}`` ``{dd}`` ``{date}``（YYYYMMDD）
    ``{hour}`` ``{minute}`` ``{second}`` ``{time}``（HHMM）``{weekday}``（星期五）
    ``{weekday_num}``（1-7，周一为 1）。模板为空或格式非法时回退默认模板。
    """
    moment = now or datetime.now()
    mapping = {
        "yyyy": f"{moment.year:04d}",
        "yy": f"{moment.year % 100:02d}",
        "mm": f"{moment.month:02d}",
        "dd": f"{moment.day:02d}",
        "date": f"{moment.year:04d}{moment.month:02d}{moment.day:02d}",
        "hour": f"{moment.hour:02d}",
        "minute": f"{moment.minute:02d}",
        "second": f"{moment.second:02d}",
        "time": f"{moment.hour:02d}{moment.minute:02d}",
        "weekday": _WEEKDAYS[moment.weekday()],
        "weekday_num": str(moment.weekday() + 1),
    }
    fmt = str(template or "").strip() or _DATE_DEFAULT_FORMAT
    try:
        result = fmt.format_map(mapping)
    except (KeyError, IndexError, ValueError):
        result = _DATE_DEFAULT_FORMAT.format_map(mapping)
    result = "".join(result.split())
    if not result:
        raise PasswordError("日期密码模板生成结果为空")
    return result


def extract_sentence(raw: str) -> str:
    """从开放 API 返回的纯文本或 JSON 中提取句子，找不到返回空串。"""
    text = str(raw or "").strip()
    if not text:
        return ""
    try:
        data = json.loads(text)
    except (ValueError, TypeError):
        return text.splitlines()[0].strip()

    def pick(value: Any, depth: int = 0) -> str:
        if depth > 4:
            return ""
        if isinstance(value, str):
            return value.strip()
        if isinstance(value, dict):
            for key in ("hitokoto", "sentence", "content", "text", "data", "message"):
                if key in value:
                    found = pick(value[key], depth + 1)
                    if found:
                        return found
        if isinstance(value, list):
            for item in value[:5]:
                found = pick(item, depth + 1)
                if found:
                    return found
        return ""

    return pick(data)


def clean_sentence(raw: str, *, max_length: int = 16, keep_punctuation: bool = False) -> str:
    """把句子整理成可输入的密码：去掉空白，默认只保留汉字/字母/数字。"""
    text = str(raw or "")
    text = "".join(ch for ch in text if not ch.isspace())
    if not keep_punctuation:
        text = "".join(ch for ch in text if ch.isalnum())
    try:
        limit = int(max_length)
    except (TypeError, ValueError):
        limit = 16
    if limit > 0:
        text = text[:limit]
    if not text:
        raise PasswordError("取到的句子整理后为空")
    return text


def fetch_sentence(
    url: str, timeout: int = 20, fetcher: Callable[[str, int], str] | None = None
) -> str:
    """请求开放 API 并返回响应文本；支持注入 fetcher 方便离线测试。"""
    target = str(url or "").strip() or DEFAULT_SENTENCE_API
    if not target.lower().startswith(("http://", "https://")):
        raise PasswordError("开放 API 地址必须以 http:// 或 https:// 开头")
    try:
        wait = max(2, min(int(timeout), 120))
    except (TypeError, ValueError):
        wait = 20
    if fetcher is not None:
        return str(fetcher(target, wait))
    request = urllib.request.Request(
        target,
        headers={
            "User-Agent": "Mozilla/5.0 (astrbot_plugin_jmcomic)",
            "Accept": "application/json, text/plain;q=0.9, */*;q=0.8",
            "Accept-Encoding": "identity",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=wait) as response:
            raw = response.read(65536)
            charset = response.headers.get_content_charset() or "utf-8"
    except Exception as exc:
        raise PasswordError(f"请求开放 API 失败：{type(exc).__name__}") from exc
    try:
        return raw.decode(charset, errors="replace")
    except LookupError:
        return raw.decode("utf-8", errors="replace")


def generate_password(
    settings: Any,
    *,
    log: Any = None,
    now: datetime | None = None,
    fetcher: Callable[[str, int], str] | None = None,
) -> PasswordResult:
    """按插件配置生成密码；API/模板异常时自动回退到随机密码并记警告（不含密码）。"""
    source = _normalize_source(getattr(settings, "password_source", SOURCE_RANDOM))

    if source == SOURCE_FIXED:
        fixed = str(getattr(settings, "fixed_password", "") or "").strip()
        if fixed:
            return PasswordResult(password=fixed, source=SOURCE_FIXED)
        if log is not None:
            log.warning("[jmcomic] 已选择固定密码但未填写，回退为随机密码")
        source = SOURCE_RANDOM

    if source == SOURCE_SENTENCE:
        try:
            raw = fetch_sentence(
                str(getattr(settings, "sentence_api_url", "") or DEFAULT_SENTENCE_API),
                int(getattr(settings, "timeout", 20) or 20),
                fetcher=fetcher,
            )
            sentence = extract_sentence(raw)
            password = clean_sentence(
                sentence,
                max_length=int(getattr(settings, "sentence_max_length", 16) or 16),
                keep_punctuation=bool(getattr(settings, "sentence_keep_punctuation", False)),
            )
            return PasswordResult(password=password, source=SOURCE_SENTENCE)
        except Exception as exc:
            if log is not None:
                log.warning(
                    "[jmcomic] 开放 API 获取句子密码失败（%s），回退为随机密码",
                    exc if isinstance(exc, PasswordError) else type(exc).__name__,
                )
            source = SOURCE_RANDOM

    if source == SOURCE_DATE:
        try:
            return PasswordResult(
                password=date_password(
                    str(getattr(settings, "date_password_format", _DATE_DEFAULT_FORMAT) or ""),
                    now,
                ),
                source=SOURCE_DATE,
            )
        except Exception as exc:
            if log is not None:
                log.warning("[jmcomic] 生成日期密码失败（%s），回退为随机密码", type(exc).__name__)
            source = SOURCE_RANDOM

    return PasswordResult(
        password=random_password(
            length=int(getattr(settings, "random_length", 12) or 12),
            digits=bool(getattr(settings, "random_digits", True)),
            lowercase=bool(getattr(settings, "random_lowercase", True)),
            uppercase=bool(getattr(settings, "random_uppercase", True)),
            symbols=bool(getattr(settings, "random_symbols", True)),
            chinese=bool(getattr(settings, "random_chinese", False)),
            symbol_chars=str(getattr(settings, "random_symbol_chars", DEFAULT_SYMBOL_CHARS) or ""),
            chinese_source=str(getattr(settings, "chinese_source", "常用汉字") or "常用汉字"),
            chinese_custom_chars=str(getattr(settings, "chinese_custom_chars", "") or ""),
        ),
        source=SOURCE_RANDOM,
    )
