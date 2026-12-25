"""检索器：从指定知识库做语义检索，过滤、聚合结果。"""

from __future__ import annotations

from dataclasses import dataclass
from itertools import chain
import logging
import re
from typing import Any

from app.core.config import get_settings
from app.rag import chroma_client, embedding, splitter, catalog

logger = logging.getLogger(__name__)

_ENTITY_ALIASES: dict[str, tuple[str, ...]] = {
    "韦春芳": ("韦春芳", "韦春花"),
    "韦春花": ("韦春花", "韦春芳"),
    "乔峰": ("乔峰", "萧峰"),
    "萧峰": ("萧峰", "乔峰"),
}


@dataclass(frozen=True, slots=True)
class QueryTerms:
    title: str
    names: tuple[str, ...]
    keywords: tuple[str, ...]
    profile: bool

    @classmethod
    def parse(cls, query: str) -> QueryTerms:
        names = tuple(_extract_query_entities(query))
        title = query.strip().rstrip("？?")
        words = (title, *_query_keywords(query, names))
        return cls(
            title,
            names,
            tuple(dict.fromkeys(w for w in words if len(w) > 1)),
            _is_profile_like_query(query),
        )

    def card_priority(self, row: dict) -> int:
        heading = row.get("heading", "")
        if not heading.endswith(("｜人物", "｜专题")):
            return 0
        # 三人及以上的共同事件可能只写在作品专题中，按原文字段匹配。
        if len(self.names) >= 3 and heading.endswith("｜专题"):
            if any(all(name in line for name in self.names) for line in row["text"].splitlines()):
                return len(self.names) + 1
        entity = row.get("entity")
        return len(self.names) - self.names.index(entity) if entity in self.names else 0


def retrieve(
    query: str,
    kb_names: list[str],
    top_k: int | None = None,
    score_threshold: float | None = None,
    model_name: str | None = None,
    where: dict[str, Any] | None = None,
    kb_models: dict[str, str] | None = None,
) -> list[dict[str, Any]]:
    """在多个知识库中检索，聚合后按相似度排序返回。

    返回结构：
        [
            {
                "text": "...", "score": 0.87,
                "kb_name": "金庸全集",
                "doc_id": 1, "doc_name": "射雕英雄传.txt",
                "chunk_index": 3, "format": "txt", "uploaded_at": "...",
            }, ...
        ]
    """
    settings = get_settings()
    top_k = top_k or int(settings.get("retrieval.default_top_k", 5))
    threshold = (
        score_threshold
        if score_threshold is not None
        else float(settings.get("retrieval.default_score_threshold", 0.5))
    )

    if not kb_names:
        return []

    terms = QueryTerms.parse(query)
    vectors = {}
    all_results = []
    failures = 0
    for kb_name in kb_names:
        try:
            collection = chroma_client.get_or_create_collection(kb_name)
            size = collection.count()
            if not size:
                continue
            name = model_name or (kb_models or {}).get(kb_name)
            if name not in vectors:
                vectors[name] = embedding.embed_query(query, model_name=name).tolist()
            dense = collection.query(
                query_embeddings=[vectors[name]],
                n_results=min(max(top_k * 6, 30), size),
                where=where,
                include=["documents", "metadatas", "distances"],
            )
        except Exception:
            failures += 1
            logger.exception("retrieval failed for knowledge base %s", kb_name)
            continue
        hits = _vector_candidates(dense, kb_name, threshold)
        keywords = _keyword_candidates(collection, kb_name, terms, where, limit=max(top_k * 4, 20))
        hits.extend(row for row in keywords if row["score"] >= threshold)
        all_results.extend(_dedupe_results(hits))

    if failures == len(kb_names):
        raise RetrievalUnavailable("向量检索暂不可用，请检查模型与索引。")
    return _rank(terms, all_results, top_k)


def _vector_candidates(data: dict, kb_name: str, threshold: float) -> list[dict]:
    docs, metadata, distances = (
        (data.get(key) or [[]])[0] for key in ("documents", "metadatas", "distances")
    )
    hits = []
    for doc, meta, distance in zip(docs, metadata, distances):
        score = 1.0 - float(distance)
        if score >= threshold and not _is_low_value_text(doc):
            hits.append(_make_item(doc, meta, score, kb_name, match_type="vector"))
    return hits


class RetrievalUnavailable(RuntimeError):
    pass


_ROLE = re.compile(
    r"^(?:请问|那位|这位)?([一-鿿·]{2,8}?)(?:真正|实际|名义上)?的(?:生父|生母|父亲|母亲|养父|师父|师傅|妻子|丈夫|双亲|父母)"
)


def role_evidence(question, items):
    """只在同一库本次命中里匹配“称谓+姓名”和人物档案。身份有歧义时放弃加权。"""
    role = _ROLE.match(question)
    if not role or len(role[1]) < 3 or catalog.entities(question):
        return []
    links = {}
    for row in items:
        for suffix in row["text"][:1000].split(role[1])[1:]:
            for size in range(min(8, len(suffix)), 1, -1):
                name = catalog.aliases().get(suffix[:size])
                if name in catalog.records():
                    links.setdefault((row.get("kb_name"), name), row)
                    break
    if len(links) != 1:
        return []
    (kb, name), clue = next(iter(links.items()))
    for row in items:
        if row.get("kb_name") == kb and row.get("heading") == name + "｜人物":
            if _chunk_key(clue) != _chunk_key(row):
                return [clue, row]
    return []


def _rank(query: QueryTerms | str, items: list[dict], limit: int) -> list[dict]:
    terms = QueryTerms.parse(query) if isinstance(query, str) else query
    names = terms.names

    linked = {_chunk_key(row) for row in role_evidence(terms.title, items)}

    # 优先完整问题与精确实体，再按相似度排列。
    def rank(row):
        score = row["score"]
        heading = row.get("heading", "")
        priority = terms.card_priority(row)
        qa = heading.rstrip("？?") == terms.title
        return (qa, priority, bool(linked) and _chunk_key(row) in linked, score)

    ordered = sorted(items, key=rank, reverse=True)
    # 同一文档中多个线索标题可能指向完全相同的事实。保留最匹配的标题，给不同证据留位置。
    unique = []
    seen = set()
    for row in ordered:
        body = row.get("text", "").partition("\n")[2].strip()
        if body.startswith("- 关键词："):
            key = (row.get("kb_name"), row.get("doc_id"), body)
            if key in seen:
                continue
            seen.add(key)
        unique.append(row)
    ordered = unique
    vectors = sorted((x for x in ordered if "vector_score" in x), key=lambda x: -x["vector_score"])
    # 先保留精确命中，再给独立向量候选预留位置。
    reserved = max(1, limit // 2)
    selected = ordered[: min(max(2, len(names)), reserved)]
    chosen = {_chunk_key(row) for row in selected}
    for row in chain(vectors[:reserved], ordered):
        if len(selected) >= limit:
            break
        key = _chunk_key(row)
        if key not in chosen:
            selected.append(row)
            chosen.add(key)
    return sorted(selected, key=rank, reverse=True)


def _make_item(
    doc: str, meta: dict[str, Any] | None, score: float, kb_name: str, match_type: str
) -> dict[str, Any]:
    item = {
        "text": doc,
        "score": round(score, 4),
        "kb_name": kb_name,
        "match_type": match_type,
    }
    if match_type == "vector":
        item["vector_score"] = item["score"]
    for k, v in (meta or {}).items():
        item.setdefault(k, v)
    _ensure_chunk_metadata(item)
    return item


def _keyword_candidates(
    col: Any, kb_name: str, terms: QueryTerms, where: dict | None, limit: int
) -> list[dict]:
    if not terms.keywords:
        return []
    try:
        conditions = [{"$contains": word} for word in terms.keywords]
        data = col.get(
            where=where,
            where_document=conditions[0] if len(conditions) == 1 else {"$or": conditions},
            include=["documents", "metadatas"],
        )
    except Exception:
        logger.warning("关键词检索失败，保留向量结果", exc_info=True)
        return []

    candidates = []
    for doc, meta in zip(data.get("documents") or [], data.get("metadatas") or []):
        if _is_low_value_text(doc):
            continue
        row = _make_item(doc, meta, 0, kb_name, match_type="keyword")
        if row.get("heading", "").rstrip("？?") == terms.title:
            score = 1.0
        elif terms.card_priority(row):
            score = 0.99
        else:
            strength = _keyword_score(terms, row)
            if strength <= 0:
                continue
            score = min(0.58 + strength, 0.97)
        row["score"] = round(score, 4)
        candidates.append(row)
    candidates.sort(key=lambda x: x["score"], reverse=True)
    return candidates[:limit]


def _chunk_key(row: dict) -> tuple:
    # 旧上传文档可能缺少编号，使用完整正文区分同一前缀的片段。
    return row.get("kb_name"), row.get("doc_id"), row.get("chunk_index"), row.get("text")


def _dedupe_results(results: list[dict[str, Any]]) -> list[dict[str, Any]]:
    deduped: dict[tuple, dict[str, Any]] = {}
    for item in results:
        key = _chunk_key(item)
        old = deduped.get(key)
        if not old:
            deduped[key] = item
        elif old["match_type"] != item["match_type"]:
            old["score"] = max(old["score"], item["score"])
            old["match_type"] = "hybrid"
            if "vector_score" in item:
                old["vector_score"] = item["vector_score"]
    return list(deduped.values())


def _is_low_value_text(text: str | None) -> bool:
    if not text:
        return True
    if re.search(r"^## .+\n+\s*- [^：\n]+：\S{1,}", text):
        return False
    cleaned = re.sub(r"^#{1,6}\s*\S+\s*", "", text.strip())
    cleaned = re.sub(r"[\s。！？；，、,.!?:：;#\-—]+", "", cleaned)
    # 有独立标题的短答案（如“黄裳是北宋人物”）也是完整证据。
    return len(cleaned) < (2 if text.lstrip().startswith(("## ", "### ")) else 8)


def _extract_query_entities(query: str) -> list[str]:
    known = catalog.entities(query)
    if known:
        return known
    # 先找句首的称谓，避免把后半句的“抚养他的父亲”识别成人名。
    role = _ROLE.match(query)
    if role:
        return [role[1]]
    patterns = [
        r"([\u4e00-\u9fff]{2,8})(?:到底)?(?:是谁|是何人|是什么人|是啥人)",
        r"([\u4e00-\u9fff]{2,4})会什么",
        r"([\u4e00-\u9fff]{2,4})学过什么",
        r"([\u4e00-\u9fff]{2,4})(?:的)?(?:长相|外貌|容貌|相貌|样貌)",
        r"([\u4e00-\u9fff]{2,4})(?:长得|生得)",
        r"([\u4e00-\u9fff]{2,4}?)(?:创立|创建|开创)",
        r"([\u4e00-\u9fff]{2,8})(?:是谁)?(?:所创|创的|创造|自创)",
        r"([\u4e00-\u9fff]{2,4}?)(?:最后)?(?:怎么|如何)?(?:死|结局|下场)",
        r"([\u4e00-\u9fff]{2,4})(?:师承|师父|师傅|武功|功夫|绝技|生平|介绍|长相|外貌|容貌|相貌|样貌)",
        r"([\u4e00-\u9fff]{2,4})的",
        r"([\u4e00-\u9fff]{2,4})是谁",
    ]
    for pattern in patterns:
        match = re.search(pattern, query)
        if match:
            entity = _clean_query_entity(match.group(1))
            if 2 <= len(entity) <= 8:
                return [entity]

    # 抽取连续中文短语，再去掉常见疑问/动作词。保守处理，只取 2-4 字。
    stop_words = {
        "什么",
        "怎么",
        "如何",
        "多少",
        "分别",
        "哪些",
        "是谁",
        "会什么",
        "武功",
        "功夫",
        "绝技",
        "师承",
        "师父",
        "师傅",
        "介绍",
        "生平",
        "长相",
        "外貌",
        "容貌",
        "相貌",
        "样貌",
        "秘密",
        "破剑式",
        "知识库",
        "机器人",
    }
    entities: list[str] = []
    for token in re.findall(r"[\u4e00-\u9fff]{2,4}", query):
        if token in stop_words:
            continue
        if any(word in token for word in stop_words):
            for word in stop_words:
                token = token.replace(word, "")
        token = _clean_query_entity(token)
        if 2 <= len(token) <= 4 and token not in entities:
            entities.append(token)
    return entities[:3]


_METADATA_FIELDS = frozenset({"heading", "heading_level", "entity", "doc_type", "section"})


def _ensure_chunk_metadata(item: dict[str, Any]) -> None:
    # 完整索引已在入库时解析过。空字段也是合法结果，例如没有标题的纯文本。
    if all(item.get(key) is not None for key in _METADATA_FIELDS):
        return
    meta = splitter.chunk_metadata(item.get("text") or "", str(item.get("doc_name") or ""))
    for key, value in meta.items():
        if item.get(key) is None or (value and not item.get(key)):
            item[key] = value


def _query_keywords(query: str, entities: tuple[str, ...]) -> list[str]:
    keywords: list[str] = []
    for entity in entities:
        for alias in _entity_aliases(entity):
            if alias and alias not in keywords:
                keywords.append(alias)

    # Keep likely proper nouns and martial-art names. This is intentionally
    # conservative: keyword search should add candidates, not dominate every query.
    for token in re.findall(r"[\u4e00-\u9fffA-Za-z0-9]{2,8}", query):
        token = _strip_question_words(token)
        if "会" in token or "的" in token:
            continue
        if len(token) >= 2 and token not in keywords:
            keywords.append(token)

    for martial_art in re.findall(r"[\u4e00-\u9fff]{1,6}(?:功|掌|剑|刀|拳|法|经|诀)", query):
        martial_art = _clean_query_entity(martial_art)
        if "会" in martial_art:
            continue
        if martial_art not in keywords:
            keywords.append(martial_art)

    return keywords[:8]


def _clean_query_entity(token: str) -> str:
    token = _strip_question_words(token)
    for word in ("会", "的", "与", "和", "及"):
        token = token.replace(word, "")
    return token.strip()


def _strip_question_words(token: str) -> str:
    for word in (
        "是谁创的",
        "谁创的",
        "谁创",
        "创的",
        "是什么",
        "是谁",
        "什么",
        "怎么",
        "如何",
        "多少",
        "分别",
        "哪些",
        "介绍",
        "讲讲",
        "说说",
        "秘密",
    ):
        token = token.replace(word, "")
    return token.strip()


def _entity_aliases(entity: str) -> tuple[str, ...]:
    return _ENTITY_ALIASES.get(entity, (entity,))


def _keyword_score(terms: QueryTerms, meta: dict[str, Any]) -> float:
    text = meta["text"]
    heading = str(meta.get("heading") or "")
    entity = str(meta.get("entity") or "")
    doc_name = str(meta.get("doc_name") or "")
    score = 0.0
    for keyword in terms.keywords:
        if not keyword:
            continue
        if keyword == entity:
            score += 0.26
        elif keyword in heading:
            score += 0.2
        elif keyword in doc_name:
            score += 0.08
        count = text.count(keyword)
        if count:
            score += min(0.18, 0.04 * count)

    if score > 0 and terms.profile and text.lstrip().startswith(("## ", "### ")):
        score += 0.08
    if score > 0 and str(meta.get("doc_type") or "") == "correction":
        score += 0.08
    return min(score, 0.38)


def _is_profile_like_query(query: str) -> bool:
    return any(
        word in query
        for word in (
            "师承",
            "师父",
            "师傅",
            "武功",
            "功夫",
            "绝技",
            "介绍",
            "生平",
            "是谁",
            "是什么",
            "长相",
            "外貌",
            "容貌",
            "相貌",
            "样貌",
        )
    )
