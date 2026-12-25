"""只读检索出的字段，检查跨片段、属性混用和追问。"""

from types import SimpleNamespace
import pytest
from app.rag.answer_extractor import extract_answer
from app.services.chat.catalog_answer import lookup, resolve_subject, relation_mismatch
from app.services.chat.local_answer import local_answer


@pytest.mark.parametrize(
    "question,field,value",
    [
        ("云海拳练习前提", "requirement", "须先修习静功。"),
        ("云海拳副作用", "side_effect", "不慎会伤筋。"),
        ("云海拳是谁的武功", "owner", "甲道人。"),
        ("云海拳谁创的", "creator", "乙真人。"),
        ("云海拳有几层", "levels", "13"),
        ("云海拳的作者", "author", "青山居士。"),
        ("云海拳作者是哪个朝代的", "author_dynasty", "西晋。"),
        ("云海拳怎样练，有什么条件", "requirement", "只需静坐。"),
    ],
)
def test_attribute_from_supplied_document(question, field, value):
    item = dict(
        kb_id=2,
        doc_id=3,
        chunk_index=4,
        heading="云海拳",
        text=f"## 云海拳\n- 类型：武功\n- {field}：{value}",
    )
    trace = {}
    assert local_answer(question, [item], trace) == (value + "层。" if value.isdigit() else value)
    assert trace["evidence"] == [(2, 3, 4)]


@pytest.mark.parametrize(
    "question",
    [
        "云海拳谁创的",
        "云海拳多少招",
        "幻阴指谁创的",
        "云海拳谁传授的",
        "云海拳有几层",
        "云海拳出自哪本书",
        "云海拳的作者是谁",
        "云海拳是乙真人的武功吗",
    ],
)
def test_unknown_attribute_does_not_select_another_field(question):
    assert not extract_answer(
        question,
        [
            dict(heading="云海拳", text="## 云海拳\n- owner：林中人。"),
            dict(heading="云海掌", text="## 云海掌\n- creator：乙真人。"),
        ],
    )


def test_evidence_cannot_join_unrelated_chunks():
    assert not extract_answer("杨过的父亲是谁？", [{"text": "杨过的父亲"}, {"text": "是杨康。"}])


def test_same_card_wrong_relation_and_aliases():
    rows = [dict(heading="萧峰｜人物", text="## 萧峰｜人物\n- 父亲：萧远山\n- 养父：乔三槐")]
    assert relation_mismatch("乔峰的父亲是谁？", "乔三槐。", rows)
    assert not relation_mismatch("乔峰的养父是谁？", "乔三槐。", rows)
    assert not relation_mismatch("乔峰和段誉的父亲是谁？", "另有其人。", rows)


def test_nested_question_requires_both_sources():
    def row(n, name, field):
        return dict(heading=name + "｜人物", text="- " + field, kb_id=1, doc_id=1, chunk_index=n)

    rows = [row(1, "郭靖", "妻子：黄蓉"), row(2, "黄蓉", "父亲：黄药师")]
    q = "郭靖的妻子的父亲是谁？"
    trace = {}
    assert not lookup(q, rows[:1], trace) and "evidence" not in trace
    assert "黄药师" in lookup(q, rows, trace)
    assert trace["evidence"] == [(1, 1, 1), (1, 1, 2)]


def test_plural_and_singular_followups():
    prev = SimpleNamespace(
        question="郭靖的妻子是谁", retrieval_params={"trace": {"focus": "黄蓉", "pair": ["郭靖", "黄蓉"]}}
    )
    assert resolve_subject("那么他们是什么关系？", [prev]) == "郭靖和黄蓉是什么关系？"
    assert resolve_subject("那他的父亲是谁？", [prev]) == "郭靖的父亲是谁？"
    assert resolve_subject("那她的父亲是谁？", [prev]) == "黄蓉的父亲是谁？"
    assert resolve_subject("那他们呢？", [SimpleNamespace(question="介绍郭靖")]) == "那他们呢？"
