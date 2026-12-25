"""识别对话对象与作品意图。这里不返回任何未检索到的作品事实。"""

import re
from app.rag.catalog import catalog, entities, aliases, records


def assistant_intent(text: str) -> str:
    """只辨认助手身份、服务范围等元问题，不把人物技能当作助手能力。"""
    q = re.sub(r"[\s，,。？?！!]+", "", text)
    q = q.replace("干嘛", "干什么").replace("干吗", "干什么")
    q = re.sub(r"(?:一些|些|点|一丁点)(?=什么|啥)", "", q)
    q = re.sub(r"(会|能|可以)(?:都|主要|具体|大概)", r"\1", q)
    if q in {
        "你好",
        "您好",
        "嗨",
        "哈喽",
        "谢谢",
        "多谢",
        "谢谢你",
        "早上好",
        "晚上好",
        "在不在",
        "在",
    } or q.rstrip("呀啊呢吗吧嘛啦") in {"你好", "您好", "嗨", "在"}:
        return "social"
    q = re.sub(r"^(?:你好|您好|嗨)?(?:请问|麻烦|请)?", "", q).rstrip("呀啊呢吗吧嘛啦")
    if re.fullmatch(
        r"(?:你|您)(?:到底|究竟)?(?:是谁|叫(?:什么|啥)(?:名字)?|是(?:个|一个)?(?:什么|啥)(?:人|东西|机器人|助手|程序)?|是(?:个|一个)?(?:AI|人工智能|机器人|真人|聊天机器人|智能助手))"
        r"|(?:你|您)?(?:能不能|可以|能)?(?:简单|先)?(?:做个自我介绍|自我介绍(?:一下|下)?|介绍(?:一下|下)?(?:你|您)?自己)",
        q,
        re.I,
    ):
        return "identity"
    if re.fullmatch(
        r"(?:你|您)(?:都)?(?:会|能|可以|能够)(?:帮我)?(?:做|干|回答|聊|查|介绍)?(?:什么|啥|哪些)(?:问题|事|事情|内容)?|(?:你|您)有(?:哪些|什么)功能|我(?:可以|能)问你什么",
        q,
    ):
        return "capabilities"
    if not entities(q) and re.fullmatch(
        r"(?:你|您|这个助手|这个机器人)(?:都|主要|还|具体)?(?:擅长什么|有啥用|是干什么的|有什么用|"
        r"有(?:什么|哪些|啥)(?:用处|本事|能力|特长|技能|用途)|(?:能|可以|会)(?:提供|帮我|做|解答|回答|聊|讨论|帮忙解决|处理)"
        r"(?:哪些|什么|啥|多大)(?:方面的|样的|类型的)?(?:问题|忙|事|事情|服务|话题|内容|功能)?)"
        r"|(?:我|咱们|我们)?(?:都)?(?:能|可以)(?:向你|跟你|和你|找你)?(?:问|请教|咨询|聊)(?:你)?(?:哪些|什么|啥)(?:问题|话题|内容)?",
        q,
    ):
        return "capabilities"
    return ""


def may_address_assistant(text: str) -> bool:
    """非标准表达让模型判断是否在问助手，明确的人物、作品或情节留给知识库。"""
    if entities(text) or re.search(
        r"《|武功|招式|门派|主角|主人公|作者|师[父傅]|父亲|母亲|妻子|人物关系|哪一[回章]|结局|(?:他|她|它)的",
        text,
    ):
        return False
    return bool(
        re.search(
            r"(?:你|您|助手|机器人|这里|这儿|咱们|我们).{0,22}(?:能|会|可以|懂|擅长|本事|用处|帮|介绍自己|拿手|特长|专长|功能|范围|聊|提问|职责|用途|有什么用|提供|解答|是什么|用法|做什么)"
            r"|(?:能|可以|怎么|如何|适合).{0,10}(?:问你|和你聊|跟你聊|向你|找你|用你|提问|请教|问些|聊些)"
            r"|(?:功能|服务|提问|知识|答疑|话题|业务|适用)(?:范围|介绍|说明|清单|示例)|^what can you do",
            text,
            re.I,
        )
    )


def assistant_reply(text: str) -> str:
    """仅供离线或请求失败时使用。"""
    intent = assistant_intent(text)
    if intent == "social":
        if "谢" in text:
            return "不客气，随时来聊金庸武侠。"
        return "你好！想聊哪位侠客、哪门武功或哪段故事？"
    if intent == "identity":
        return "我是金庸武侠问答助手，可以帮你查人物关系、讲解武功和梳理小说情节。"
    if intent == "capabilities":
        return "当前只能查阅已选知识库。你可以问金庸作品中的人物关系、武功或门派，也可以接着上一轮追问。"
    return ""


def _strip_request(text: str) -> str:
    return re.sub(
        r"^(?:你好|您好)?(?:请问|请你|请|麻烦你|麻烦|你能不能|你能|你可以|能不能|能否|可以|能)?"
        r"(?:给我|帮我|跟我|为我|向我|帮忙)?(?:用几句话|简单|大概|简要|详细|简短|简略)?",
        "",
        text,
    )


def person_request(q: str) -> tuple[str, str] | None:
    """保留书名限定，别名只用于找回人物，不用于推断人物所属作品。"""
    text = _strip_request(re.sub(r"[《》〈〉\s，,。？！?!]", "", q).rstrip("啊呢吗吧呀嘛"))
    match = re.fullmatch(
        r"(?P<verb>介绍|说说|讲讲|聊聊|谈谈|我想了解|讲解)?(?:一下|下)?"
        r"(?:(?P<book>[一-鿿]{2,8}?)(?:中|里|里面)的?)?"
        r"(?P<person>[一-鿿·]{2,8}?)(?P<suffix>这个人(?:物)?|是谁|是什么人|的生平|的经历|的简介|简介)?",
        text,
    )
    if not match or not (match["verb"] or match["suffix"]):
        return None
    person = aliases().get(match["person"])
    if person not in records():
        return None
    return person, match["book"] or ""


def book_names(q: str) -> list[str]:
    return [name for name in entities(q) if "主角" in catalog()["专题"].get(name, {})]


def book_request(q: str) -> tuple[str, str] | None:
    """仅在整句询问一本书时匹配，保留书中人物、情节和版本问题。"""
    titles = book_names(q)
    if len(titles) != 1:
        return None
    name = titles[0]
    text = re.sub(r"[《》〈〉\s，,。？！?!]", "", q).rstrip("啊呢吗吧呀嘛")
    left, _, right = text.partition(name)
    left = _strip_request(left)
    left = re.sub(r"(?:金庸(?:写的|的|所著的)?(?:武侠)?(?:小说|作品)?|小说|作品)$", "", left)
    right = re.sub(
        r"^(?:这|那|该)(?:本|部|个|篇)?(?:金庸的?)?(?:武侠)?(?:作品|书|小说|故事|著作)", "", right
    ).removeprefix("的")
    if (left in ("谁写的", "谁创作的") and not right) or (left == "谁是" and right == "作者"):
        return name, "作者"
    if not re.fullmatch(
        r"(?:我?想(?:了解|知道|听听|听)|介绍|概括|总结|讲解|简述|聊聊|说说|谈谈|讲讲|讲|说|谈|了解|告诉我)?(?:一下|下)?",
        left,
    ):
        return None
    for field, pattern in (
        ("作者", r"作者(?:是谁)?|(?:是)?谁(?:写|创作)的"),
        (
            "背景",
            r"(?:(?:故事|时代|历史|年代|时间)?背景(?:是什么|如何)?|(?:故事)?(?:发生|设定|讲的是|是)(?:在|于)?(?:哪个|什么|哪一)(?:时代|朝代|年代|时期)(?:的故事)?)",
        ),
        (
            "主题",
            r"(?:核心|主要|思想)?(?:主题|主旨|立意)(?:是什么|有哪些)?|(?:主要)?(?:想|要)?表达(?:了|的)?什么(?:思想|主题)?",
        ),
        (
            "主角",
            r"(?:主要)?(?:讲|写)(?:的是|了)谁(?:的故事)?|(?:主要人物|主角|主人公)(?:是|有)?(?:哪几位|哪几个|哪些人?|谁|哪位)?",
        ),
        (
            "简介",
            r"(?:内容|剧情|故事|故事情节|情节|小说|作品|主要内容|主要情节)?(?:简介|梗概|概要|大意|概述|介绍|是什么|是怎样的|讲了什么)?|(?:主要|大概|大致|到底)?(?:讲述|讲|写|说)(?:了|的是|的|了个|了一个)?(?:什么|啥|怎样的|什么样的)(?:故事|内容|情节)?|是(?:一部|一本)?(?:什么|什么样的|怎样的)(?:书|小说|作品)",
        ),
    ):
        if re.fullmatch(pattern, right):
            return name, field
    return None


def book_followup(q: str, previous: str) -> str:
    last = book_request(previous)
    if not last:
        return q
    name, field = last
    titles = book_names(q)
    if titles:
        if len(titles) == 1 and re.fullmatch(
            r"(?:那|那么)?《?" + re.escape(titles[0]) + r"》?呢[？?]?", q
        ):
            return f"《{titles[0]}》的{field}？"
        return q
    rest = re.sub(r"^(?:那么|那)?(?:它|这本书|这部小说|这部作品|该书|这本小说|该作品|本书)(?:的)?", "", q)
    if rest in ("谁写的", "谁写的？", "谁写的?"):
        return f"《{name}》的作者是谁？"
    candidate = f"《{name}》的{rest}"
    if rest and book_request(candidate):
        return candidate
    return q
