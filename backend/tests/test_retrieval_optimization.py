"""无需访问真实模型和向量库的检索回归。"""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from types import SimpleNamespace
from unittest.mock import Mock
import time

import numpy as np
import pytest
from app.rag import chroma_client, embedding, retriever, splitter


def test_metadata_is_reused_but_old_index_is_repaired(monkeypatch):
    text = "## 黄蓉｜人物\n- 父亲：黄药师"
    original = splitter.chunk_metadata(text)
    parse = Mock(wraps=splitter.chunk_metadata)
    monkeypatch.setattr(splitter, "chunk_metadata", parse)
    retriever._ensure_chunk_metadata(dict(text=text, **original))
    parse.assert_not_called()
    for missing in [
        dict(heading="自定义标题"),
        dict(original, heading=None),
        dict(heading=None, text="普通文本"),
    ]:
        row = {"text": text, **missing}
        retriever._ensure_chunk_metadata(row)
        assert row["heading"] == (missing.get("heading") or ("黄蓉｜人物" if row["text"] == text else ""))
        assert all(row.get(key) is not None for key in original)
    assert parse.call_count == 3


def test_one_vector_per_model_one_count_per_collection(monkeypatch):
    text = "## 黄蓉｜人物\n- 父亲：黄药师"
    meta = dict(doc_id=1, chunk_index=1, **splitter.chunk_metadata(text))
    collections = {name: Mock() for name in ("甲", "乙", "丙", "空")}
    for name, col in collections.items():
        col.count.return_value = int(name != "空")
        col.query.return_value = dict(documents=[[text]], metadatas=[[meta]], distances=[[0.25]])
        col.get.return_value = dict(documents=[text], metadatas=[meta])
    embed = Mock(return_value=np.ones(2))
    parse = Mock(wraps=retriever._extract_query_entities)
    monkeypatch.setattr(retriever, "_extract_query_entities", parse)
    monkeypatch.setattr(chroma_client, "get_or_create_collection", collections.__getitem__)
    monkeypatch.setattr(embedding, "embed_query", embed)
    where = {"format": "md"}
    result = retriever.retrieve(
        "黄蓉的父亲是谁",
        list(collections),
        top_k=5,
        kb_models={"甲": "m", "乙": "m", "丙": "n"},
        where=where,
    )
    assert [row["kb_name"] for row in result] == ["甲", "乙", "丙"]
    assert all(row["match_type"] == "hybrid" and row["vector_score"] == 0.75 for row in result)
    assert embed.call_count == 2 and parse.call_count == 1
    for name, col in collections.items():
        col.count.assert_called_once_with()
        if name == "空":
            col.query.assert_not_called()
        else:
            assert col.query.call_args.kwargs["where"] == col.get.call_args.kwargs["where"] == where


def test_model_cold_start_is_shared_and_failure_is_retriable(monkeypatch):
    name = embedding._DEFAULT_MODEL
    monkeypatch.setattr(embedding, "_model_cache", {})
    model = object()
    start = Barrier(6, timeout=5)

    def load(key):
        time.sleep(0.02)
        return model, "fastembed"

    loader = Mock(side_effect=OSError("临时错误"))
    monkeypatch.setattr(embedding, "_load_model", loader)
    with pytest.raises(OSError):
        embedding._get_model(name)
    loader.side_effect = load

    def read(_):
        start.wait()
        return embedding._get_model(name)

    with ThreadPoolExecutor(max_workers=6) as pool:
        assert list(pool.map(read, range(6))) == [(model, "fastembed", name)] * 6
    assert loader.call_count == 2


def test_cached_vectors_expire_and_cannot_be_mutated(monkeypatch):
    model = Mock()
    model.query_embed.return_value = [[1.0, 0.5]]
    now = [10.0]
    settings = {"cache.enabled": True, "cache.vector_ttl": 5}
    monkeypatch.setattr(embedding, "time", SimpleNamespace(monotonic=lambda: now[0]))
    monkeypatch.setattr(embedding, "get_settings", lambda: settings)
    monkeypatch.setattr(embedding, "_normalize_model_name", lambda name: name)
    monkeypatch.setattr(embedding, "_get_model", lambda name: (model, "fastembed", name))
    monkeypatch.setattr(embedding, "_query_cache", {})
    monkeypatch.setattr(embedding, "_QUERY_CACHE_MAX", 2)
    embedding.embed_query("黄蓉", "a")[0] = 0
    assert embedding.embed_query("黄蓉", "a")[0] == 1
    embedding.embed_query("黄蓉", "a")[0] = 0
    assert embedding.embed_query("黄蓉", "a")[0] == 1
    assert model.query_embed.call_count == 1
    embedding.embed_query("黄蓉", "b")
    now[0] += 6
    embedding.embed_query("黄蓉", "a")
    embedding.embed_query("郭靖", "a")
    assert model.query_embed.call_count == 4 and len(embedding._query_cache) <= 2
    settings["cache.enabled"] = False
    embedding.embed_query("郭靖", "a")
    assert model.query_embed.call_count == 5


def test_role_link_comes_from_retrieved_text_and_has_one_unambiguous_person():
    terms = retriever.QueryTerms.parse("那位神秘访客真正的生父和抚养他的父亲分别是谁？")
    assert terms.names == ("神秘访客",)

    def row(n, heading, text, kb="甲"):
        return dict(
            kb_name=kb,
            doc_id=1,
            chunk_index=n,
            heading=heading,
            entity=heading.split("｜")[0],
            text=text,
            score=0.3 + n / 100,
        )

    clue = row(1, "自编故事", "故事中的神秘访客杨过和其他人结伴远行。")
    card = row(2, "杨过｜人物", "## 杨过｜人物\n- 父亲：测试人物")
    other = row(3, "无关内容", "别的故事")
    assert {x["chunk_index"] for x in retriever._rank(terms, [clue, card, other], 2)} == {1, 2}
    assert not retriever.role_evidence(terms.title, [card, other])
    assert not retriever.role_evidence(terms.title, [clue, dict(card, kb_name="乙")])
    assert not retriever.role_evidence(terms.title, [clue, card, row(4, "另一本", "神秘访客黄蓉")])


def test_group_query_has_no_injected_book_and_prioritizes_shared_entry():
    terms = retriever.QueryTerms.parse("段誉、虚竹和萧峰结拜后怎么排行？")
    assert terms.names == ("段誉", "虚竹", "萧峰")
    assert terms.card_priority(
        dict(heading="任意专题｜专题", text="- 结拜：萧峰、虚竹和段誉。")
    ) > terms.card_priority(dict(heading="段誉｜人物", entity="段誉", text="- 作品：某作品"))
