"""用授权检索和完整 HTTP 管线验证日常问法、追问、拒答与模型状态。"""

from types import SimpleNamespace
import pytest
from app.rag import catalog, llm, retriever
from app.services.chat.conversation import assistant_reply, book_request, book_followup
from app.services.chat.catalog_answer import lookup
from app.services.chat.runtime import _message_details, _related_questions
from app.services.chat.generation import _model_call


@pytest.mark.parametrize(
    "q", ["你是什么", "你是谁呀？", "请介绍一下你自己", "你是机器人吗", "你好，你能帮我做什么？"]
)
def test_assistant(q):
    assert "金庸" in assistant_reply(q)


@pytest.mark.parametrize(
    "q", ["你是什么时候认识杨过的", "介绍一下杨过", "你能介绍一下天龙八部吗", "你是谁的师父"]
)
def test_do_not_intercept_named_subjects(q):
    assert not assistant_reply(q)


@pytest.mark.parametrize(
    "q",
    [
        "介绍一下天龙八部这个作品",
        "可以给我讲讲《天龙八部》吗？",
        "天龙八部这本小说主要讲了什么",
        "概括一下《天龙八部》",
        "《天龙八部》剧情梗概",
    ],
)
def test_book_wording_and_scope(q):
    assert book_request(q) == ("天龙八部", "简介")
    assert not lookup(q, [], {})
    row = dict(
        kb_id=4,
        doc_id=99,
        chunk_index=0,
        heading="天龙八部｜专题",
        text="## 天龙八部｜专题\n- 简介：仅限本次检索提供的摘要。",
    )
    tr = {}
    assert lookup(q, [row], tr) == "仅限本次检索提供的摘要。"
    assert tr["evidence"] == [(4, 99, 0)]


def test_books_and_people_are_distinct():
    for q in (
        "天龙八部中乔峰的父亲是谁",
        "《天龙八部》第一回原文是什么",
        "杨过出自哪部作品",
        "对比天龙八部和射雕英雄传",
        "天龙八部新修版有什么变化",
    ):
        assert not book_request(q)
    assert book_request("《天龙八部》的作者是谁？") == ("天龙八部", "作者")
    assert book_request("《天龙八部》的主角是谁？") == ("天龙八部", "主角")
    assert book_request("《天龙八部》的背景？") == ("天龙八部", "背景")


def test_title_switch():
    q = "介绍一下《天龙八部》"
    for raw, expected in [
        ("这部小说的主角呢？", ("天龙八部", "主角")),
        ("它的背景呢？", ("天龙八部", "背景")),
        ("那《笑傲江湖》呢？", ("笑傲江湖", "背景")),
        ("它的主题是什么？", ("笑傲江湖", "主题")),
    ]:
        q = book_followup(raw, q)
        assert book_request(q) == expected
    assert book_followup("那郭靖呢？", q) == "那郭靖呢？"


def test_titles_have_profiles():
    books = [(k, v) for k, v in catalog.catalog()["专题"].items() if "主角" in v]
    assert len(books) == 15
    for name, entry in books:
        assert all(entry.get(k) for k in ("背景", "主题", "作者", "简介"))
        assert name in entry["简介"]
        assert all(catalog.records()[person]["简介"] for person in entry["主角"].split("、"))


def test_history_uses_local_evidence_and_never_returns_markdown():
    log = SimpleNamespace(
        question="介绍一下令狐冲",
        sources=[{"text": "## 令狐冲｜人物\n\n- 妻子：任盈盈\n- 师父：岳不群"}],
        retrieval_params={
            "trace": {
                "answer_path": "catalog",
                "related": ["您可能还想知道：## 令狐冲｜人物\n- 妻子：任盈盈"],
            }
        },
    )
    out = _message_details(log)
    assert set(out["related"]) == {"令狐冲的妻子是谁？", "令狐冲的师父是谁？"}
    assert out["answer_mode"] == "知识库直答"
    assert not _related_questions([{"text": "## 标题\n内容"}])


def test_model_rejection_and_errors_are_observable(monkeypatch):
    monkeypatch.setattr(llm, "llm_enabled", lambda: True)
    monkeypatch.setattr(llm, "_complete", lambda *args, **kwargs: "太短")
    tr = {}
    assert not _model_call(tr, "generate", llm.generate_answer, "问题", ["材料"], [])
    assert tr["llm_status"] == "incomplete" and tr["timing_ms"]["model"] >= 0

    def fail(*a, **kwargs):
        raise TimeoutError("sensitive data")

    assert not _model_call(tr, "generate", fail)
    assert (
        tr["llm_error_type"] == "TimeoutError"
        and tr["llm_status"] == "error"
        and "sensitive" not in str(tr)
    )


def test_dedupe_identical_facts_keeps_other_sources():
    def row(kb, n, topic):
        return dict(
            kb_name=kb,
            doc_id=2,
            chunk_index=n,
            heading=topic,
            text=f"## {topic}\n\n- 关键词：相同。相同事实",
            score=0.9,
        )

    rows = [row("甲", 1, "甲"), row("甲", 2, "乙"), row("乙", 1, "丙")]
    assert len(retriever._rank("人物关系", rows, 5)) == 2


def test_polite_alias_and_scoped_intro():
    from app.services.chat.conversation import person_request

    assert person_request("能不能介绍一下《天龙八部》里的乔峰") == ("萧峰", "天龙八部")
    assert person_request("能给我介绍下令狐冲吗") == ("令狐冲", "")
    assert not person_request("介绍一下令狐冲的师父")
    assert book_request("书剑恩仇录主要讲的是谁") == ("书剑恩仇录", "主角")
    assert book_request("雪山飞狐是哪个朝代的故事") == ("雪山飞狐", "背景")


def test_raw_fields_are_not_an_answer():
    from app.rag.answer_extractor import extract_answer, plain_text

    text = "- 主角：陈家洛 - 作者：金庸"
    assert not plain_text(text)
    assert not extract_answer("陈家洛是谁？", [{"text": text}])
