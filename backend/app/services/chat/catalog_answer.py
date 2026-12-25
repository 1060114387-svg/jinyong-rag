"""从当前授权结果中的字段取值。人名词典只负责找主语，不提供答案。"""

import re
from dataclasses import dataclass
from app.services.chat.conversation import book_request, book_followup, person_request
from app.rag.catalog import aliases, entities, records
from app.services.chat.evidence import cite

_FIELDS = {
    "父母": r"父母|爸妈|双亲|爹娘|父亲和母亲",
    "义父": r"义父|干爹",
    "养父": r"养父",
    "父亲": r"父亲|生父|爸爸|父王|爹|谁的儿子|谁的女儿",
    "母亲": r"母亲|生母|妈妈|娘亲",
    "师父": r"师父|师傅|师承|拜谁为师",
    "妻子": r"妻子|老婆|夫人|娶了|娶的|媳妇",
    "丈夫": r"丈夫|老公|嫁给|嫁了",
    "子女": r"子女|孩子|儿女",
    "住处": r"住在|住哪|住处|居住",
    "轻功": r"轻功",
    "门派": r"门派|帮会|总舵主|哪个派|哪一派|何门何派",
    "主角": r"主角|主人公",
    "作品": r"哪本书|哪本小说|哪部|哪一部|出自|作品|哪些小说|是什么书",
    "性格": r"性格|个性",
    "武功": r"哪些武功|武功|武学|绝学|功夫|绝技|剑法",
    "别名": r"别名|外号|绰号|另一个名字",
    "简介": r"介绍|讲讲|说说|聊聊|生平|是谁|简介",
}
# 专题字段由主题和提问意图共同决定，避免只看一个词就返回。
_TOPICS = {
    "断臂": r"(?:砍|断|斩).*(?:臂|胳膊)|(?:臂|胳膊).*(?:砍|断|斩)",
    "十六年": r"十六年|16年",
    "守襄阳": r"守.*襄阳",
    "雁门关": r"雁门关.*(?:自尽|自杀)|为何自尽",
    "绰号由来": r"(?:为何|为什么|怎么).*东邪",
    "帮助": r"谁.*帮助|谁帮",
    "降龙十八掌": r"(?:用|使).*降龙十八掌",
    "独孤九剑": r"独孤九剑.*(?:传|教)|(?:传|教).*独孤九剑",
    "首届": r"第[一1](?:届|次).*谁|谁.*第[一1](?:届|次)|首次.*(?:胜者|夺魁)",
    "次数": r"几次|多少次|几届",
    "顺序": r"顺序|先后",
    "结拜": r"结拜|长幼|结义",
    "创始": r"谁创|创始|谁发明",
    "原貌": r"原来|原本|最初|几掌|多少掌|多少招",
    "名单": r"分别|哪些|都有谁|哪几位",
    "秘密": r"藏|秘密",
    "围攻": r"起因|结果|为何|为什么|经过",
    "周芷若": r"周芷若.*(?:嫁|誓)",
    "破剑式": r"破剑式",
    "自宫": r"自宫",
}


RELATIONS = {"妻子", "丈夫", "师父", "父亲", "母亲", "义父"}


def field_for(q):
    return next((k for k, p in _FIELDS.items() if re.search(p, q)), None)


def resolve_subject(q, logs):
    """从已解析的最近一轮恢复指代与省略关系，避免将整句当成人名。"""
    if not logs:
        return q
    prev = logs[-1]
    meta = (getattr(prev, "retrieval_params", None) or {}).get("trace", {})
    last = meta.get("rewritten_query") or prev.question
    rewritten = book_followup(q, last)
    if rewritten != q:
        return rewritten
    subjects = [n for n in entities(last) if n in records()]
    if not subjects:
        return q
    field = field_for(last)
    new = re.fullmatch(r"(?:那|那么)?([\u4e00-\u9fff]{2,5}?)呢[？?]?", q)
    if new and new[1] in records() and field:
        return f"{new[1]}的{field}是什么？" if field != "简介" else "介绍一下" + new[1]
    pronoun = re.match(r"^(那么|那)?([他她])(们)?", q)
    if not pronoun:
        return q
    rest = q[pronoun.end() :]
    if pronoun[3]:
        pair = meta.get("pair") or subjects
        return "和".join(pair) + rest if len(pair) == 2 else q
    if len(subjects) > 1 and not meta.get("focus"):
        return q
    # “杨过的父亲”后问“那他的母亲”仍指杨过。“郭靖的妻子”后问“那她的父亲”则指妻子。
    same_person = bool(pronoun[1]) and (field, field_for(rest)) in {("父亲", "母亲"), ("母亲", "父亲")}
    focus = meta.get("focus") if field in RELATIONS and not same_person else None
    if pronoun[1] and (
        (field == "妻子" and pronoun[2] == "他") or (field == "丈夫" and pronoun[2] == "她")
    ):
        focus = None
    return (focus or subjects[0]) + rest


@dataclass
class Entry:
    name: str
    fields: dict
    source: dict


def _entries(results):
    entries = {}
    for row in results:
        title = row.get("heading") or ""
        header = row["text"].partition("\n")[0].strip()
        if header.startswith("#") and header.lstrip("# ").strip() != title:
            continue
        if not title.endswith(("｜人物", "｜专题")):
            continue
        fields = dict(re.findall(r"^- ([^：\n]+)：([^\n]+)", row["text"], re.M))
        name = title.split("｜")[0]
        if not fields:
            continue
        if name not in entries:
            entries[name] = Entry(name, fields, row)
        else:
            # 同名卡片有不同取值时不凭排名裁决，也不把另一张卡片的值挂到第一张的引用上。
            stored = entries[name].fields
            for key in fields.keys() & stored.keys():
                if fields[key] != stored[key]:
                    del stored[key]
    return entries


# 只检查直接询问某人单项关系的问句。多跳、比较和情节问题不可用单一字段裁决。
_DIRECT_RELATION = re.compile(
    r"(?:请问|请告诉我)?([一-鿿·]{2,8}?)的?(亲生父亲|亲生母亲|生父|生母|父亲|母亲|义父|养父|妻子|丈夫|师父|师傅)"
    r"(?:是谁|叫什么(?:名字)?|是哪位|有哪些|分别是谁)[？?。]?"
)


def direct_relation(question):
    match = _DIRECT_RELATION.fullmatch(question)
    if not match or "的" in match[1]:
        return None
    return aliases().get(match[1], match[1]), field_for(match[2])


def relation_mismatch(question, answer, cited):
    relation = direct_relation(question)
    if not relation:
        return False
    subject, key = relation
    entry = _entries(cited).get(subject)
    if not entry or key not in entry.fields:
        return False
    names = [part.split("（")[0].strip() for part in entry.fields[key].split("、")]
    if not all(re.fullmatch(r"[一-鿿·]{2,8}", name) for name in names):
        return False
    mentioned = set(entities(answer))
    present = [n in answer or aliases().get(n, n) in mentioned for n in names]
    if "分别" in question or "有哪些" in question:
        return not all(present)
    return not any(present)


def format_field(entry, key, q):
    name = entry.name
    fields = entry.fields
    if key == "父母":
        if not all(k in fields for k in ("父亲", "母亲")):
            return ""
        return f"{name}的父亲是{fields['父亲']}，母亲是{fields['母亲']}。"
    value = fields.get(key, "")
    if not value:
        return ""
    if "只给" in q or "只回答" in q:
        return value
    if key == "简介":
        return value
    if key == "作品" and "《" not in value:
        return f"{name}出自" + "、".join("《" + v + "》" for v in value.split("、")) + "。"
    if key == "主角":
        return f"《{name}》的主要人物有{value}。"
    if key == "妻子" and "、" in value:
        return f"{name}有{len(value.split('、'))}位夫人，分别是{value}。"
    if key == "父亲" and fields.get("养父"):
        return f"{name}的生父是{value}，养父是{fields['养父']}。"
    if key == "门派" and "绝学" in value:
        return f"{name}是{value}。"
    if key == "门派" and value.endswith("（总舵主）"):
        return f'{name}是{value.removesuffix("（总舵主）")}的总舵主。'
    if key == "武功" and value.startswith("曾"):
        return f"{name}{value}。"
    if key == "门派":
        return f"{name}所属门派或组织为{value}。" if "原属" not in value else f"{name}{value}。"
    return f"{name}的{key}是{value}。"


def _book_answer(request, entries, q, trace):
    name, field = request
    entry = entries.get(name)
    if not entry or field not in entry.fields:
        return ""
    cite(trace, entry.source)
    trace["catalog_field"] = field
    if field == "主角":
        return format_field(entry, field, q)
    if field == "作者":
        return f"《{name}》的作者是{entry.fields[field]}。"
    return entry.fields[field]


def _topic_answer(names, entries, q, trace):
    required = set(names)
    # 多人共同事件也可以收录在作品专题里。只读本次命中、且同一字段覆盖所有对象的资料。
    if len(names) > 1:
        names = [*names, *(n for n in entries if n not in required)]
    # 一道题有多个实体时，按问题中的事件和关系选择字段。
    for name in names:
        e = entries.get(name)
        if not e:
            continue
        for key, pattern in _TOPICS.items():
            if key in e.fields and re.search(pattern, q):
                if not required.issubset({name, *entities(e.fields[key])}):
                    continue
                cite(trace, e.source)
                return (f"{name}是" if key == "名单" else "") + e.fields[key].rstrip("。") + "。"
    return ""


def _nested_answer(owner, chain, entries, q, trace):
    # 两段关系都必须在当前授权结果里。
    other = entries.get(owner.fields.get(chain[1])) if owner else None
    if not other or not other.fields.get(chain[2]):
        return ""
    cite(trace, owner.source, other.source)
    return format_field(other, chain[2], q)


_LINK_FIELDS = ("师父", "妻子", "丈夫", "父亲", "母亲", "义父", "兄弟", "姐姐", "妹妹", "徒弟", "子女")
_COMPARE_FIELDS = {"性格", "父母", "父亲", "母亲", "师父", "武功", "妻子", "门派", "作品"}


def _pair_answer(people, entries, key, q, trace):
    a, b = people
    if key in _COMPARE_FIELDS and re.search("分别|各自|比较|对比|差异|区别", q):
        pair = [entries[n] for n in people if n in entries]
        parts = [format_field(e, key, q) for e in pair]
        if len(pair) != 2 or not all(parts):
            return ""
        cite(trace, *(e.source for e in pair))
        return "".join(parts)
    if any(word in q for word in ("关系", "在一起", "结婚")):
        for owner, other in ((a, b), (b, a)):
            entry = entries.get(owner)
            if not entry:
                continue
            links = [
                field
                for field in _LINK_FIELDS
                if other in entry.fields.get(field, "").split("（")[0].split("、")
            ]
            if links:
                cite(trace, entry.source)
                if "兄弟" in links:
                    return format_field(entry, "兄弟", q)
                return f"{other}是{owner}的" + "，也是其".join(links) + "。"
    if key in RELATIONS and any(word in q for word in ("吗", "是不是", "嫁给")):
        owner, other = (b, a) if re.search(r"是(?:不是)?" + re.escape(b) + r"的", q) else (a, b)
        entry = entries.get(owner)
        if entry and key in entry.fields:
            cite(trace, entry.source)
            yes = other in entry.fields[key].split("、")
            return ("是的。" if yes else "这个说法不成立。") + format_field(entry, key, q)
    return ""


def _single_answer(target, entries, key, q, trace):
    if key in RELATIONS | {"武功", "养父", "父母"} and re.search(
        "为什么|为何|怎么死|死因|如何去世|几岁|多大|哪里人|谁杀|哪一年|的(?:师父|妻子|丈夫|父亲|母亲|义父)的|的(?:武功|功夫)是谁创",
        q,
    ):
        return ""
    e = entries.get(target)
    if not e:
        return ""
    if key == "简介" and not re.fullmatch(
        r"(?:请|请你)?(?:详细|简单|简要)?(?:介绍一下|介绍下|介绍|说说|讲讲|聊聊)?"
        + re.escape(target)
        + r"(?:是谁|是什么人|的生平|简介)?[？?。]?",
        q,
    ):
        return ""
    if key == "简介" and key not in e.fields:
        labels = ["作品", "门派", "父亲", "母亲", "武功"]
        ans = "".join(format_field(e, k, q) for k in labels if k in e.fields)
    else:
        ans = format_field(e, key, q)
    if not ans:
        return ""
    cite(trace, e.source)
    if key in RELATIONS:
        value = e.fields[key].split("、")[0]
        if value in records():
            trace.update(focus=value, pair=[target, value])
    return ans


_SKIP = (
    "怎么死",
    "如何死",
    "死因",
    "怎么去世",
    "有多少岁",
    "几岁",
    "哪一年",
    "哪里人",
    "是谁杀",
    "为什么死",
)


def lookup(q, results, trace):
    names = entities(q)
    if not names or any(word in q for word in _SKIP):
        return ""
    entries = _entries(results)
    if not entries:
        return ""
    book = book_request(q)
    if book:
        return _book_answer(book, entries, q, trace)
    person = person_request(q)
    if person:
        name, title = person
        entry = entries.get(name)
        if entry and entry.fields.get("简介"):
            if title and title not in entry.fields.get("作品", "").split("、"):
                return ""
            cite(trace, entry.source)
            trace["catalog_field"] = "简介"
            return entry.fields["简介"]
    topic = _topic_answer(names, entries, q, trace)
    if topic:
        return topic
    people = [n for n in names if n in records()]
    key = field_for(q)
    trace["catalog_field"] = key
    if len(people) == 1:
        chain = re.search(r"的(妻子|丈夫|父亲|母亲|师父)的(父亲|母亲|妻子|丈夫|师父)", q)
        if chain:
            return _nested_answer(entries.get(people[0]), chain, entries, q, trace)
    if len(people) == 1 and (re.search("同一个人|一个人吗|同一人", q)):
        e = entries.get(people[0])
        other = (
            next((n for n in e.fields.get("别名", "").split("、") if n and n in q and e.name in q), None)
            if e
            else None
        )
        if other:
            cite(trace, e.source)
            return f"{other}和{e.name}是同一个人。"
    if key == "主角":
        book = next((entries[n] for n in names if n in entries and "主角" in entries[n].fields), None)
        if book:
            cite(trace, book.source)
            ans = format_field(book, key, q)
            if people and "吗" in q:
                ans = ("是的。" if people[0] in book.fields[key] else "不是。") + ans
            return ans
    if len(people) == 2:
        return _pair_answer(people, entries, key, q, trace)
    if len(people) > 2:
        return ""
    if len(names) > 1 and people:
        entry = entries.get(people[0])
        if not entry or not set(names).issubset({people[0], *entities(entry.fields.get("作品", ""))}):
            return ""
    return _single_answer(people[0] if people else names[0], entries, key, q, trace)
