"""从检索片段中选取原句或字段。这里不加载题库，也不从不同片段合成句子。"""

import re

from app.rag.catalog import entities

# 问法只标识所需的属性。值必须出现在同一主题的原文中。
_ATTRIBUTES = (
    (r"作者.*(?:朝代|年代|时期)", ("author_dynasty",)),
    (r"谁创|谁所创|创始人|创立者|创作者|谁发明", ("creator", "创始人")),
    (r"作者|谁写", ("author", "attributed_author", "作者")),
    (r"是谁的|所有者|持有者", ("owner", "持有者")),
    (r"谁传授|谁教|传授者", ("instructor", "传授者")),
    (r"前提|要求|条件|门槛", ("requirement", "修炼条件")),
    (r"副作用|反噬|危害", ("side_effect", "副作用")),
    (r"缺陷|弱点|弊端", ("defect", "缺陷")),
    (r"几层|多少层", ("levels", "层数")),
    (r"几招|多少招", ("moves_count", "招数")),
    (r"(?<!哪)几式|多少式", ("total_forms",)),
    (r"几路|多少路", ("route_count", "total_routes")),
    (r"哪几式|有哪些招式", ("forms",)),
    (r"属于何派|门派", ("school", "门派")),
    (r"核心|要旨|要诀", ("core", "core_principle", "要旨")),
    (r"出自|哪部小说|哪本书", ("出处",)),
    (r"别名|又称", ("别名",)),
)
_RELATION = re.compile(
    r"(?:请问)?([一-鿿·]{2,8}?)的(父亲|母亲|师父|师傅|义父|养父|丈夫|妻子)(?:是谁|叫什么(?:名字)?|是哪位)"
)
_RAW = re.compile(
    r"(?:^|\s)[#>*-]|关键词[：:]|[a-z_]{3,}[：:]|##|｜人物|｜专题|```|标准答案：|适用问法关键词：|字段：|相似度|来源：|AI导读|知识库原文"
)


def plain_text(text):
    return bool(text.strip() and not _RAW.search(text) and not text.endswith(("：", ":", "？", "?")))


def _literal(q, rows):
    relation = _RELATION.fullmatch(q)
    if relation and "的" not in relation[1]:
        pattern = re.compile(
            re.escape(relation[1])
            + r"的?"
            + re.escape(relation[2])
            + r"(?:是|名叫|为|：)[一-鿿·]{2,8}(?=[，。；、\n]|$)"
        )
    else:
        intro = re.fullmatch(
            r"(?:请)?(?:介绍一下|介绍下|介绍|讲讲|说说)([一-鿿·]{2,8})|([一-鿿·]{2,8})(?:是谁|是什么人)",
            q,
        )
        if not intro:
            return
        subject = intro[1] or intro[2]
        pattern = re.compile(
            r"(?:^|(?<=[。！？\n]))" + re.escape(subject) + r"(?:是|，)[^。！？\n]{2,230}(?=。|$)"
        )
    for row in rows:
        for match in pattern.finditer(row["text"]):
            if plain_text(match[0]):
                yield match[0] + "。", row


def _fields(q, rows):
    names = set(entities(q))
    for row in rows:
        heading = (row.get("heading") or "").strip()
        if not heading or heading not in q or "｜" in heading:
            continue
        # 只匹配本节主题，避免把提到该词的其他人物条目当成答案。
        if not names.issubset(entities(row["text"])):
            continue
        fields = dict(re.findall(r"^- ([^：\n]+)：([^\n]+)", row["text"], re.M))
        for line in row["text"].splitlines():
            if not line.startswith("- 关键词："):
                continue
            terms, _, text = line.removeprefix("- 关键词：").partition("。")
            if not plain_text(text) or not names.issubset(entities(heading + "\n" + text)):
                continue
            if any(
                len(t) >= 2
                and t in q
                and t not in {"是谁", "人物", "什么", "关系", "为何", "原因", "为什么", "怎么"}
                for t in terms.split("、")
            ):
                yield text, row
        tail = q.replace(heading, "", 1)
        keys = next((keys for pattern, keys in _ATTRIBUTES if re.search(pattern, tail)), ())
        for key in keys:
            value = fields.get(key, "").strip()
            if plain_text(value) and names.issubset(entities(heading + "\n" + value)):
                unit = {
                    "levels": "层",
                    "moves_count": "招",
                    "total_forms": "式",
                    "total_routes": "路",
                    "route_count": "路",
                }.get(key, "")
                yield value + unit + "。" if value.isdigit() else value, row
                break


def extract_answer(question, results):
    """有多个互相不一致的候选时不选第一条，留给用户澄清。"""
    q = question.strip().rstrip("？?。")
    if re.search(
        r"第.{1,6}[回章]|版本|新修版|旧版|原文|分别|对比|比较|是不是|有没有|吗$|的.{1,3}的(?:父亲|母亲|师父|妻子|丈夫)",
        q,
    ):
        return None
    for extract in (_literal, _fields):
        candidates = {answer: row for answer, row in extract(q, results)}
        if candidates:
            return next(iter(candidates.items())) if len(candidates) == 1 else None
    return None
