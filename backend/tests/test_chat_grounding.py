"""权限范围、上下文、脱敏和输出来源必须走同一套生产入口。"""

import json
from types import SimpleNamespace
from uuid import uuid4
import pytest
from fastapi.testclient import TestClient
from app.core.config import get_settings
from app.core.database import SessionLocal
from app.core.security import create_token
from app.main import app
from app.models import ChatLog, KnowledgeBase, User
from app.rag import retriever
from app.services.chat.catalog_answer import resolve_subject


@pytest.fixture
def send():
    with TestClient(app) as client, SessionLocal() as db:
        admin = db.query(User).filter_by(username="admin").one()
        client.headers["Authorization"] = "Bearer " + create_token({"user_id": admin.id})
        kb = KnowledgeBase(name="scope-" + uuid4().hex[:8])
        db.add(kb)
        db.commit()
        sid = client.post("/api/v1/chat/sessions", json={"kb_ids": [kb.id]}).json()["data"]["id"]

        def post(q, **kw):
            return client.post(f"/api/v1/chat/sessions/{sid}/messages", json={"question": q, **kw})

        post.history = lambda: client.get(f"/api/v1/chat/sessions/{sid}/messages").json()["data"]
        yield post


@pytest.mark.parametrize(
    "q,kw",
    [(q, {}) for q in ("", "  ", "？", "！…", "。", "a" * 2001)]
    + [
        ("令狐冲属于哪个门派？", kw)
        for kw in (
            {"top_k": 0},
            {"top_k": 101},
            {"score_threshold": -1},
            {"score_threshold": 1.1},
            {"uploaded_start": "bad-date"},
            {"uploaded_start": "2026-12-25", "uploaded_end": "2026-12-24"},
        )
    ],
)
def test_reject_before_rules(send, q, kw):
    assert send(q, **kw).status_code == 400


def test_no_facts_from_empty_kb(send):
    data = send("乔峰和萧峰是不是同一个人？").json()["data"]
    assert not data["sources"] and "没有找到" in data["answer"]


def test_dates_before_ranking(send, monkeypatch):
    def unexpected(**kw):
        pytest.fail("no matching documents")

    monkeypatch.setattr(retriever, "retrieve", unexpected)
    assert (
        "没有找到"
        in send("郭靖的妻子是谁？", uploaded_start="2099-01-01T00:00:00+08:00").json()["data"]["answer"]
    )


def test_mask_all_outputs_and_log(send, monkeypatch):
    cfg = get_settings().raw["security"]
    monkeypatch.setitem(cfg, "sensitive_words", ["测试代号", "黄蓉"])
    monkeypatch.setitem(cfg, "refusal_keywords", ["拒答标记"])
    monkeypatch.setattr(
        retriever,
        "retrieve",
        lambda **kw: [
            dict(
                kb_name=kw["kb_names"][0],
                doc_id=55,
                doc_name="黄蓉.md",
                chunk_index=2,
                score=0.95,
                text="## 郭靖｜人物\n- 妻子：黄蓉",
                heading="郭靖｜人物",
            )
        ],
    )
    for q in ["测试代号怎么上传文档？", "郭靖的妻子是谁？", "测试代号拒答标记怎么上传文档？"]:
        data = send(q).json()["data"]
        with SessionLocal() as db:
            log = db.get(ChatLog, data["id"])
            txt = json.dumps(
                [data, log.question, log.answer, log.sources, log.retrieval_params], ensure_ascii=False
            )
            assert "黄蓉" not in txt and "测试代号" not in txt
        if "郭靖" in q:
            assert data["sources"] and "**" in data["answer"]
        if "拒答标记" in q:
            assert data["answer"] == cfg["refusal_message"]


def test_uploaded_text_is_authoritative(send, monkeypatch):
    monkeypatch.setattr(
        retriever,
        "retrieve",
        lambda **kw: [
            dict(
                kb_name=kw["kb_names"][0],
                doc_id=23,
                doc_name="test.md",
                chunk_index=4,
                score=0.9,
                text="林小鱼的师父是白云道人。",
            )
        ],
    )
    data = send("林小鱼的师父是谁？").json()["data"]
    assert "白云道人" in data["answer"] and len(data["sources"]) == 1
    assert not send("黄蓉的父亲是谁？").json()["data"]["sources"]


def test_retrieval_errors_distinct_from_missing(send, monkeypatch):
    def broken(**kw):
        raise retriever.RetrievalUnavailable("向量服务异常")

    monkeypatch.setattr(retriever, "retrieve", broken)
    assert send("介绍一下郭靖").json()["data"]["answer"] == "向量服务异常"


def test_ambiguous_followup_does_not_pick_first_person():
    assert (
        resolve_subject("他的师父是谁", [SimpleNamespace(question="比较郭靖和杨过的性格差异")])
        == "他的师父是谁"
    )


def test_short_book_card():
    assert not retriever._is_low_value_text("## 连城诀｜专题\n\n- 主角：狄云")


def test_short_exact_faq():
    assert not retriever._is_low_value_text("## 黄裳是哪个朝代的人物\n\n黄裳是北宋人物。")


def test_offline_flow_and_evidence(send, monkeypatch):
    from app.rag import llm
    from app.rag.catalog import render
    from app.rag.splitter import split_markdown, chunk_metadata

    chunks = split_markdown(render(), 800, 80)

    def search(query, kb_names, **kwargs):
        if kwargs.get("where"):
            return []
        return [
            dict(
                kb_name=kb_names[0],
                doc_id=8,
                doc_name="江湖档案.md",
                chunk_index=i,
                text=text,
                score=0.99,
                **chunk_metadata(text, "江湖档案.md"),
            )
            for i, text in enumerate(chunks)
            if text.split("｜")[0].removeprefix("## ") in query
        ]

    monkeypatch.setattr(retriever, "retrieve", search)
    monkeypatch.setattr(llm, "llm_enabled", lambda: False)
    monkeypatch.setattr(llm, "_complete", lambda *a, **kw: pytest.fail("离线模式禁止发起外部请求"))
    who = send("你是什么").json()["data"]
    assert "问答助手" in who["answer"] and not who["sources"]
    person = send("介绍一下令狐冲").json()["data"]
    assert "笑傲江湖" in person["answer"] and person["answer_mode"] == "知识库直答"
    assert "令狐冲的师父是谁？" in person["related"] and all("#" not in x for x in person["related"])
    book = send("介绍一下天龙八部这个作品").json()["data"]
    assert all(x in book["answer"] for x in ["北宋", "萧峰", "段誉", "虚竹"]) and book["sources"]
    assert "retrieval" in book["timing_ms"] and "model" not in book["timing_ms"]
    assert "北宋" in send("它的背景呢？").json()["data"]["answer"]
    assert "五岳剑派" in send("那笑傲江湖呢？").json()["data"]["answer"]
    filtered = send("介绍一下天龙八部这个作品", document_format="pdf").json()["data"]
    assert not filtered["sources"] and not filtered["related"] and "没有找到" in filtered["answer"]


@pytest.fixture
def online(send, monkeypatch):
    """只替换网络边界。保留路由、权限、生成、引用校验和历史读写。"""
    from app.rag import llm

    calls, replies = [], []

    def complete(messages, limit, *, diagnostics):
        calls.append(messages)
        assert limit > 0
        if not replies:
            pytest.fail("unexpected model call")
        value = replies.pop(0)
        if isinstance(value, Exception):
            raise value
        diagnostics.update(llm_model="test-model", llm_finish="stop")
        usage = diagnostics.setdefault("llm_tokens", {"input": 0, "output": 0})
        usage["input"] += 100
        usage["output"] += 20
        return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)

    def search(query, kb_names, where=None, **kwargs):
        if where:
            return []
        texts = [
            "## 鹿鼎记｜专题\n\n- 简介：《鹿鼎记》讲述韦小宝的经历。\n- 主角：韦小宝\n- 主题：情义与立场。",
            "## 郭靖｜人物\n\n- 妻子：黄蓉",
            "## 黄蓉｜人物\n\n- 父亲：黄药师",
            "## 测试问答\n\n谁是主角？",
            "## 谁是《鹿鼎记》的主人公\n\n小说《鹿鼎记》的主人公是韦小宝。",
        ]
        return [
            dict(
                kb_name=kb_names[0],
                doc_id=100 + i,
                doc_name="江湖档案.md" if i != 4 else "06_补正条目_常见问答.md",
                heading=text.splitlines()[0][3:],
                chunk_index=i,
                score=0.9,
                text=text,
            )
            for i, text in enumerate(texts)
        ]

    monkeypatch.setattr(retriever, "retrieve", search)
    monkeypatch.setattr(llm, "llm_enabled", lambda: True)
    monkeypatch.setattr(llm, "_complete", complete)
    return SimpleNamespace(
        ask=lambda q, **opts: send(q, **opts).json()["data"],
        history=send.history,
        calls=calls,
        replies=replies,
    )


def test_online_generation_precedes_catalog_and_preserves_history(online):
    novel = "《鹿鼎记》中的韦小宝在情义和立场之间左右为难。"
    help_text = "我能聊金庸作品。比如，你想了解哪部小说？"
    online.replies.extend([dict(kind="answer", answer=novel, sources=[1]), help_text])
    book = online.ask("介绍一下鹿鼎记这个作品呢")
    help_reply = online.ask("你都会些什么")
    assert len(online.calls) == 2
    payload = json.loads(online.calls[0][-1]["content"])
    assert len(payload["材料"]) == 1 and novel not in str(payload) and "答案" not in payload
    assert book["answer"] == novel and [x["chunk_index"] for x in book["sources"]] == [0]
    assert help_reply["answer"] == help_text and not help_reply["sources"]
    assert len(online.calls[1]) == 2 and "鹿鼎记" not in str(online.calls[1])
    for message in (book, help_reply):
        assert message["model_status"] == "accepted" and message["model_used"]
        assert message["answer_mode"] == "模型生成" and message["model_name"] == "test-model"
        assert message["model_tokens"] == {"input": 100, "output": 20}
        assert 0 <= message["timing_ms"]["model"] <= message["response_ms"]
    assert online.history() == [book, help_reply]


def test_exact_faq_does_not_short_circuit_generation(online):
    online.replies.append(dict(kind="answer", sources=[1], answer="韦小宝。"))
    data = online.ask("谁是《鹿鼎记》的主人公？")
    assert data["model_used"] and data["answer"] == "韦小宝。"
    assert data["sources"][0]["chunk_index"] == 4


def test_online_relationship_followup_uses_only_selected_sources(online):
    online.replies.extend(
        [
            dict(kind="answer", answer="黄蓉。", sources=[1, 1]),
            dict(kind="answer", answer="黄药师。", sources=[1]),
        ]
    )
    wife = online.ask("郭靖的妻子是谁？")
    father = online.ask("她的父亲是谁？")
    assert all(len(json.loads(call[-1]["content"])["材料"]) == 1 for call in online.calls)
    assert [x["chunk_index"] for x in wife["sources"]] == [1]
    assert [x["chunk_index"] for x in father["sources"]] == [2]
    assert "黄蓉的父亲" in json.loads(online.calls[1][-1]["content"])["问题"]
    assert father["answer"] == "黄药师。"


def test_rephrase_refreshes_evidence_and_drops_old_length(online):
    online.replies.extend(
        [
            dict(kind="answer", sources=[1], answer=["主角是韦小宝。", "他面临情义和立场的抉择。"]),
            dict(kind="answer", sources=[1], answer="韦小宝面临两难。"),
        ]
    )
    first = online.ask("用两句话介绍《鹿鼎记》")
    assert first["model_used"] and first["answer"].count("。") == 2
    second = online.ask("换个说法，用一句话再说一遍")
    assert second["model_used"] and second["answer"] == "韦小宝面临两难。"
    assert "两句话" not in str(online.calls[1]) and "一句话" in str(online.calls[1])
    assert second["sources"] and len(online.calls[1]) == 2
    assert not online.ask("换个说法", document_format="pdf")["sources"]


@pytest.mark.parametrize(
    "q",
    [
        "你能做点啥？",
        "你都会些什么呀",
        "你可以提供哪些方面的服务？",
        "我第一次用，能跟你聊点儿啥，有没有例子？",
        "你主要擅长哪一块，有啥拿手的？",
        "请介绍一下你自己",
        "你好",
    ],
)
def test_assistant_dialogue_without_retrieval(online, q, monkeypatch):
    monkeypatch.setattr(retriever, "retrieve", lambda **kwargs: pytest.fail("不能把助手问题拿去检索小说"))
    online.replies.append("我是金庸武侠问答助手，你想从哪部作品开始聊？")
    data = online.ask(q)
    assert data["model_used"] and data["model_status"] == "accepted" and not data["sources"]
    assert online.calls[0][-1]["content"] == q


def test_private_fields_and_scope_before_generation(online, monkeypatch):
    settings = get_settings().raw["security"]
    monkeypatch.setitem(settings, "refusal_keywords", ["禁止测试"])
    monkeypatch.setitem(settings, "sensitive_words", ["测试代号", "情义"])
    for data in (
        online.ask("禁止测试，你都会些什么"),
        online.ask("介绍一下鹿鼎记", document_format="pdf"),
        online.ask("介绍一下令狐冲", kb_ids=[99999999]),
    ):
        assert not data["model_used"] and not data["sources"]
    assert not online.calls
    online.replies.append(dict(kind="answer", answer="主角是韦小宝。", sources=[1]))
    data = online.ask("测试代号，鹿鼎记的主角是谁？")
    assert data["model_used"] and "测试代号" not in str(online.calls) and "情义" not in str(online.calls)


@pytest.mark.parametrize(
    "reply,status",
    [
        (TimeoutError("internal"), "error"),
        ("bad-response", "invalid_format"),
        (dict(kind="answer", answer="韦小宝。", sources=[0]), "invalid_citation"),
        (dict(kind="answer", answer="韦小宝。", sources=[True]), "invalid_citation"),
        (dict(kind="answer", answer="韦小宝。", sources=[2]), "invalid_citation"),
        (dict(kind="assistant", answer="我知道。", sources=[]), "invalid_citation"),
        (dict(kind="answer", answer="郭靖是主角。", sources=[1]), "unsupported_entity"),
    ],
)
def test_model_errors_are_visible_and_never_impersonate_generation(online, reply, status):
    attempts = 1 if status == "error" else 2
    online.replies.extend([reply] * attempts)
    data = online.ask("介绍一下鹿鼎记这个作品呢")
    assert data["model_attempts"] == len(online.calls) == attempts
    assert data["model_retry_reason"] == (status if attempts == 2 else "")
    assert data["model_status"] == status and data["answer_mode"] == "本地回退"
    assert not data["model_used"] and data["sources"] and "韦小宝" in data["answer"]
    assert "internal" not in str(data)


def test_no_invented_references_for_insufficient_evidence(online):
    online.replies.append(dict(kind="insufficient", answer="", sources=[]))
    data = online.ask("介绍一下鹿鼎记这个作品呢")
    assert data["model_attempts"] == len(online.calls) == 1
    assert data["model_status"] == "insufficient" and not data["model_used"]
    assert data["answer_mode"] == "资料不足" and not data["sources"] and not data["related"]
    assert "没有找到" in data["answer"]


def test_unmatched_dialogue_uses_retrieval(online):
    online.replies.extend(["NO_MATCH", dict(kind="answer", answer="韦小宝。", sources=[1])])
    data = online.ask("你能告诉我那个在情义和立场之间挣扎的少年叫什么吗？")
    assert data["model_used"] and data["sources"] and len(online.calls) == 2


def test_assistant_timeout_is_labelled(online):
    online.replies.append(TimeoutError("private info"))
    data = online.ask("你都会些什么")
    assert data["answer_mode"] == "本地回退" and not data["model_used"] and not data["sources"]
    assert "金庸" in data["answer"] and "private" not in str(data)


def test_model_citation_order_survives_history(online):
    online.replies.append(
        dict(kind="answer", answer="黄蓉的父亲是黄药师，郭靖的妻子是黄蓉。", sources=[3, 2, 3])
    )
    data = online.ask("郭靖和黄蓉是什么关系，黄蓉的父亲又是谁？")
    assert data["model_used"]
    assert [src["chunk_index"] for src in data["sources"]] == [2, 1]
    assert online.history()[-1]["sources"] == data["sources"]


def test_pronoun_with_connective_uses_previous_answer(online):
    online.replies.extend(
        [
            dict(kind="answer", answer="黄蓉。", sources=[1]),
            dict(kind="answer", answer="黄药师。", sources=[1]),
        ]
    )
    online.ask("郭靖的妻子是谁？")
    assert online.ask("那她的父亲是谁？")["model_used"]
    assert "黄蓉的父亲" in json.loads(online.calls[-1][-1]["content"])["问题"]


def test_scoped_history_rejects_old_library_and_filters(monkeypatch):
    from app.rag import llm
    from app.services.chat.pipeline import _model_history

    monkeypatch.setattr(llm, "llm_enabled", lambda: True)

    def log(n, libraries, sources):
        return SimpleNamespace(
            question=f"问题{n}",
            answer=f"答案{n}",
            retrieval_params={"trace": {"kb_ids": libraries}},
            sources=[{"kb_id": kb} for kb in sources],
        )

    logs = [
        log(1, [1], [1]),
        log(2, [1], [1]),
        log(3, [1, 2], [1]),
        log(4, [1], [1, 2]),
        log(5, [1], []),
        log(6, [1], [1]),
    ]

    def history(q="她的父亲是谁", where=None, instruction=""):
        return _model_history(logs, q, [1], where, instruction, get_settings())

    assert [row["content"] for row in history()] == ["问题2", "答案2", "问题6", "答案6"]
    assert not history("郭靖是谁")
    assert not history(where={"format": "md"})
    assert not history(instruction="换个说法")


def test_explicit_zero_beats_session_threshold():
    from app.services.chat.pipeline import _retrieval_parameters
    from app.services.chat.schemas import MessageIn

    sess = SimpleNamespace(top_k=9, score_threshold=0.85)
    body = MessageIn(question="杨过的师父是谁")
    assert _retrieval_parameters(body.question, body, sess, get_settings())[1:] == (9, 0.85)
    body.top_k, body.score_threshold = 2, 0.0
    assert _retrieval_parameters(body.question, body, sess, get_settings())[1:] == (2, 0.0)


def test_rollback_keeps_other_sessions_and_uses_turn_order():
    with TestClient(app) as client, SessionLocal() as db:
        admin = db.query(User).filter_by(username="admin").one()
        client.headers["Authorization"] = "Bearer " + create_token({"user_id": admin.id})

        def new_session():
            sid = client.post("/api/v1/chat/sessions", json={}).json()["data"]["id"]
            return f"/api/v1/chat/sessions/{sid}"

        first, second = new_session(), new_session()
        for path, question in [
            (first, "你好"),
            (second, "嗨"),
            (first, "谢谢"),
            (second, "您好"),
            (first, "早上好"),
        ]:
            client.post(path + "/messages", json={"question": question}).raise_for_status()

        def questions(path):
            return [item["question"] for item in client.get(path + "/messages").json()["data"]]

        client.post(first + "/rollback/100").raise_for_status()
        assert questions(first) == ["你好", "谢谢", "早上好"]
        client.post(first + "/rollback/2").raise_for_status()
        assert questions(first) == ["你好", "谢谢"]
        assert questions(second) == ["嗨", "您好"]


def test_retry_reuses_same_material_without_sending_bad_answer(online):
    online.replies.extend(
        [
            dict(kind="answer", answer="郭靖在此处的错误回复。", sources=[1]),
            dict(kind="answer", answer=["韦小宝是主人公。", "他面临情义与立场的两难。"], sources=[1]),
        ]
    )
    data = online.ask("用两句话介绍《鹿鼎记》")
    assert data["model_used"] and data["model_attempts"] == 2
    assert data["model_retry_reason"] == "invalid_format" and data["model_status"] == "accepted"
    assert online.calls[0][1:] == online.calls[1][1:] and online.calls[0][0] != online.calls[1][0]
    assert "错误回复" not in str(online.calls[1]) and "错误回复" not in str(data)
    assert data["model_tokens"] == {"input": 200, "output": 40}
    assert len(data["sources"]) == 1 and data["answer"].count("。") == 2
    assert online.history() == [data]


def test_wrong_relationship_in_same_citation_needs_correction(online, monkeypatch):
    monkeypatch.setattr(
        retriever,
        "retrieve",
        lambda **kw: [
            dict(
                kb_name=kw["kb_names"][0],
                doc_name="测试.md",
                heading="杨过｜人物",
                text="## 杨过｜人物\n- 母亲：穆念慈\n- 父亲：杨康",
                doc_id=10,
                chunk_index=2,
                score=0.93,
            )
        ],
    )
    online.replies.extend(
        [dict(kind="answer", answer=name, sources=[1]) for name in ("穆念慈。", "杨康。")]
    )
    data = online.ask("杨过的父亲是谁？")
    assert data["answer"] == "杨康。" and data["model_retry_reason"] == "rejected"
    assert data["model_attempts"] == 2 and data["model_used"]
    assert "父母" in online.calls[1][0]["content"]


def test_repair_preserves_rewrite_and_discards_old_citation(online):
    online.replies.extend(
        [
            dict(kind="answer", answer="黄蓉。", sources=[1]),
            dict(kind="answer", answer="来源：黄蓉。", sources=[1]),
            dict(kind="insufficient", sources=[], answer=""),
        ]
    )
    online.ask("郭靖的妻子是谁？")
    data = online.ask("换个说法，用一句话再说一遍")
    assert data["model_retry_reason"] == "rejected" and data["model_status"] == "insufficient"
    assert data["model_attempts"] == 2 and not data["sources"] and not data["model_used"]
    assert "一句话" in str(online.calls[-1]) and online.calls[-1][1:] == online.calls[-2][1:]
    assert len(online.calls[-1]) == 2


def test_filter_and_budget_are_not_retried():
    from app.rag.llm import can_retry

    assert not can_retry({"llm_status": "incomplete", "llm_finish": "content_filter"})
    assert not can_retry(
        {"llm_status": "invalid_format", "timing_ms": {"model": 29500, "retrieval": 27000}}
    )
    assert can_retry({"llm_status": "incomplete", "llm_finish": "length"})


def test_offline_rewrite_respects_changed_library_filters(online, monkeypatch):
    from app.rag import llm

    monkeypatch.setattr(llm, "llm_enabled", lambda: False)
    first = online.ask("介绍一下《鹿鼎记》")
    assert first["sources"]
    second = online.ask("换个说法", document_format="pdf")
    assert not second["sources"] and "韦小宝" not in second["answer"]
    assert not online.calls


def test_missing_chapter_never_uses_a_book_summary_as_original(online):
    data = online.ask("《鹿鼎记》第九十九回的第一句话是什么？")
    assert data["answer_mode"] == "资料不足" and "章节" in data["answer"]
    assert not online.calls and not data["model_used"] and not data["model_attempts"]
    assert not data["sources"] and not data["related"]


def test_quote_retry_requires_exact_text_in_the_cited_chapter(online, monkeypatch):
    def search(**kw):
        return [
            dict(
                kb_name=kw["kb_names"][0],
                doc_name="自编故事.md",
                heading=f"第{i}回",
                text=f"## 第{i}回\n\n{text}",
                doc_id=50,
                chunk_index=i,
                score=0.9,
            )
            for i, text in [(11, "山脚下刮起了风。"), (12, "山间响起三声钟。")]
        ]

    monkeypatch.setattr(retriever, "retrieve", search)
    online.replies.extend(
        [
            dict(kind="answer", sources=[1], answer=text)
            for text in ("原文是‘山脚下刮起了风。’", "原文是“山间响起三声钟。”")
        ]
    )
    data = online.ask("第十二回的第一句话是什么？")
    assert data["model_attempts"] == 2 and data["model_used"] and "三声钟" in data["answer"]
    assert "山脚下" not in str(online.calls) and data["sources"][0]["chunk_index"] == 12
    assert data["model_retry_reason"] == "rejected"


def test_unverified_quote_does_not_leak_into_fallback(online):
    online.replies.extend(
        [dict(kind="answer", sources=[1], answer="韦小宝的原话是：'这句并不存在。'")] * 2
    )
    data = online.ask("《鹿鼎记》里韦小宝的第一句台词是什么？")
    assert data["model_attempts"] == 2 and not data["model_used"]
    assert "这句并不存在" not in str(data) and not data["sources"]


def test_online_missing_evidence_does_not_reuse_old_qa_when_offline(online, monkeypatch):
    from app.rag import llm

    online.replies.append(dict(kind="answer", answer="韦小宝。", sources=[1]))
    assert online.ask("谁是《鹿鼎记》的主人公？")["model_used"]
    monkeypatch.setattr(llm, "llm_enabled", lambda: False)
    monkeypatch.setattr(retriever, "retrieve", lambda **opts: [])
    result = online.ask("谁是《鹿鼎记》的主人公？")
    assert "韦小宝" not in result["answer"] and not result["sources"]
    assert len(online.calls) == 1


def test_indirect_subject_requires_both_identity_and_relationship(online, monkeypatch):
    def search(**kw):
        texts = [
            "## 某卷\n神秘访客杨过在院里等候。",
            "## 杨过｜人物\n- 父亲：杨康",
            "## 无关资料\n与本轮无关。",
        ]
        return [
            dict(
                kb_name=kw["kb_names"][0],
                doc_name="自编材料.md",
                heading=t.splitlines()[0][3:],
                text=t,
                doc_id=11,
                chunk_index=i,
                score=0.91,
            )
            for i, t in enumerate(texts)
        ]

    monkeypatch.setattr(retriever, "retrieve", search)
    online.replies.extend(
        [dict(kind="answer", answer="神秘访客杨过的父亲是杨康。", sources=refs) for refs in ([2], [1])]
    )
    data = online.ask("神秘访客的父亲是谁？")
    assert (
        data["model_used"]
        and data["model_attempts"] == 2
        and data["model_retry_reason"] == "invalid_citation"
    )
    assert [s["chunk_index"] for s in data["sources"]] == [0, 1]
    assert "无关资料" not in str(online.calls)
    materials = json.loads(online.calls[0][-1]["content"])["材料"]
    assert (
        len(materials) == 1
        and "神秘访客杨过" in materials[0]["正文"]
        and "父亲：杨康" in materials[0]["正文"]
    )


def test_rewritten_relation_omits_unnecessary_history(online):
    online.replies.extend(
        [dict(kind="answer", answer=name, sources=[1]) for name in ("黄蓉。", "黄药师。")]
    )
    online.ask("郭靖的妻子是谁？")
    data = online.ask("那她的父亲是谁？")
    assert data["model_used"] and "郭靖的妻子" not in str(online.calls[-1])
    assert "黄蓉的父亲" in str(online.calls[-1])
