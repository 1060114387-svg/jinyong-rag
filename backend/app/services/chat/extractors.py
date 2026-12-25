"""从自然语言问题中抽取实体、关系与主题。"""

from __future__ import annotations

import re

from app.services.chat.text import _clean_profile_person_name, _normalize_question_prefix


def _extract_name_from_relation_answer(answer: str) -> str:
    if not answer:
        return ""
    m = re.search(r"是([\u4e00-\u9fff·]{2,8})(?:，|。|、|$)", answer)
    if m:
        return _clean_profile_person_name(m.group(1)) or m.group(1)
    return ""


def _extract_who_topic(query: str) -> str:
    text = query.strip()
    m = re.match(
        r"^(?:请问|帮我看看|帮我查一下|查一下)?([\u4e00-\u9fff]{2,8})(?:到底)?(?:是谁|是何人|是什么人|是啥人)[？?]?$",
        text,
    )
    if not m:
        return ""
    return m.group(1).strip(" ，。")


def _extract_intro_topic(query: str) -> str:
    text = query.strip()
    text = re.sub(r"^(请|帮我|给我)?(简单|详细)?(介绍一下|介绍下|介绍|讲讲|说说)", "", text)
    text = re.sub(
        r"(是什么|是谁|是啥|有什么缺陷|有哪些缺陷|缺陷是什么|有什么弱点|有哪些弱点|怎么练|如何练|生平|经历|介绍|简介|？|\?)$",
        "",
        text,
    )
    text = text.strip(" ，。")
    return text


def _extract_biography_target(query: str) -> str:
    text = query.strip()
    text = re.sub(r"(的)?(生平|经历|一生|故事|？|\?)$", "", text)
    text = re.sub(r"^(介绍|讲讲|说说|聊聊)(一下|下)?", "", text)
    return text.strip(" ，。")


def _parse_relation_query(query: str) -> tuple[str, str] | None:
    text = _normalize_question_prefix(query).strip().strip("？?")
    relation_words = (
        ("parents", ("父母", "双亲", "爸妈", "爹娘")),
        ("father", ("亲生父亲", "亲生父", "生父", "父亲", "爸爸", "爹", "养父")),
        ("mother", ("母亲", "妈妈", "生母", "养母")),
        ("master", ("师父", "师傅", "师承")),
        ("wife", ("妻子", "老婆", "夫人")),
        ("romance", ("红颜知己", "红颜", "喜欢谁", "爱谁", "爱人", "恋人", "伴侣", "喜欢的人")),
    )
    for relation, words in relation_words:
        words_re = "|".join(re.escape(word) for word in words)
        patterns = [
            rf"^([\u4e00-\u9fff]{{2,8}}?)(?:有|共有)(?:七个|几个|多少个|几位|多少位)?(?:{words_re})(?:是谁|是哪些人|有哪些|是谁啊|分别是谁)?$",
            rf"^([\u4e00-\u9fff]{{2,8}}?)(?:的)?(?:七个|几个|这些|那些|所有|各个)?(?:{words_re})(?:是谁|是哪些人|有哪些|是谁啊|分别是谁)?$",
            rf"^([\u4e00-\u9fff]{{2,8}}?)(?:的)?(?:七个|几个|这些|那些|所有|各个)?(?:{words_re})",
        ]
        for pattern in patterns:
            m = re.search(pattern, text)
            if m:
                target = m.group(1).rstrip("的")
                target = re.sub(r"[共有]+$", "", target)
                if target and not _looks_like_relation_false_positive(target, relation):
                    return target, relation
    return None


def _looks_like_relation_false_positive(target: str, relation: str) -> bool:
    # 避免“叶二娘是谁”这类名字中带亲属字的实体被误拆。
    if relation in ("father", "mother") and len(target) < 2:
        return True
    return False


def _extract_relation_target(query: str) -> str:
    query = _normalize_question_prefix(query)
    patterns = [
        r"^([\u4e00-\u9fff]{2,8}?)(?:的)?(?:亲生父亲|亲生父|生父|养父|父亲|爸爸|爹|亲生母亲|亲生母|生母|养母|母亲|妈妈|师父|师傅|师承|妻子|老婆|夫人)",
    ]
    for pattern in patterns:
        m = re.search(pattern, query)
        if m:
            return m.group(1).rstrip("的")
    return ""
