"""相同问法在无材料、材料变化和冲突时应有不同结果。"""

import pytest
from app.services.chat.extractors import _extract_intro_topic, _parse_relation_query
from app.services.chat.local_answer import local_answer


def row(text, heading="", n=1):
    return dict(kb_id=5, doc_id=7, chunk_index=n, heading=heading, text=text, doc_name="上传材料.md")


def test_extract_intro_topic():
    assert _extract_intro_topic("请详细介绍一下张无忌") == "张无忌"


def test_parse_relation_query():
    assert _parse_relation_query("杨过的师父是谁") == ("杨过", "master")
    assert _parse_relation_query("令狐冲的妻子是谁") == ("令狐冲", "wife")


@pytest.mark.parametrize(
    "question",
    [
        "杨过的师父是谁？",
        "降龙十八掌是谁创的？",
        "武当七侠分别是谁？",
        "东邪西毒是谁？",
        "郭靖怎么死的？",
        "介绍一下郭靖",
        "金庸写了哪些小说？",
        "药王门掌门和石万嗔、程灵素？",
    ],
)
def test_no_preloaded_answer(question):
    for results in ([], [row("只有一份与问题无关的材料。")]):
        trace = {}
        assert "没有找到" in local_answer(question, results, trace)
        assert "evidence" not in trace


def test_same_question_follows_uploaded_material():
    for n, name in enumerate(["林大海", "陈小溪"]):
        item = row(f"## 郭靖｜人物\n- 妻子：{name}", "郭靖｜人物", n)
        trace = {}
        assert local_answer("郭靖的妻子是谁？", [item], trace) == f"郭靖的妻子是{name}。"
        assert trace["evidence"] == [(5, 7, n)]
        assert (
            local_answer("郭靖的妻子是谁？", [row(f"郭靖的妻子是{name}。")], {})
            == f"郭靖的妻子是{name}。"
        )


def test_exact_title_needs_real_section_and_does_not_depend_on_filename():
    q = "杨过的师父是谁"
    valid = row(f"## {q}\n\n本次授权文档的原句。", q)
    assert local_answer(q + "？", [valid], {}) == "本次授权文档的原句。"
    for item in [
        row("## 错误标题\n\n其他主题的回答。", q),
        row(f"## {q}\n\n", q),
        row(f"## {q}\n- 关键词：师父。", q),
    ]:
        assert "没有找到" in local_answer(q, [item], {})


def test_conflicting_sections_or_cards_are_not_arbitrarily_selected():
    q = "郭靖的妻子是谁"
    for heading, body in [(q, "文档记载为"), ("郭靖｜人物", "- 妻子：")]:
        rows = [
            row(f"## {heading}\n\n{body}{name}", heading, n)
            for n, name in enumerate(("林大海", "陈小溪"))
        ]
        trace = {}
        assert "没有找到" in local_answer(q, rows, trace)
        assert "evidence" not in trace


def test_nested_relation_cannot_fall_back_to_single_field():
    entries = [row("## 郭靖｜人物\n- 妻子：黄蓉\n- 父亲：郭啸天", "郭靖｜人物")]
    for q in (
        "郭靖的妻子的父亲是谁？",
        "郭靖的义父的父亲是谁？",
        "郭靖的妻子怎么死的？",
        "郭靖的妻子第一次在哪一回登场？",
    ):
        assert "没有找到" in local_answer(q, entries, {})


def test_keyword_answer_comes_from_only_the_matching_line():
    item = row(
        "## 丁典\n- 关键词：死因、怎么死。丁典在测试故事中因病去世。\n- 关键词：第一次相遇、场合。另有其事。",
        "丁典",
    )
    trace = {}
    assert local_answer("丁典怎么死的？", [item], trace) == "丁典在测试故事中因病去世。"
    assert trace["evidence"] == [(5, 7, 1)]
    assert "没有找到" in local_answer("丁典小时候住在哪里？", [item], {})
