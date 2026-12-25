"""Compare raw embedding recall with hybrid retrieval on a fixed local corpus."""

import json, sys, statistics, time, argparse
from pathlib import Path
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.rag import embedding, chroma_client, retriever

# Require every expected term in the same chunk. Count missing content separately.
PROBES = [
    ("杨过的双亲叫什么", "杨过 杨康 穆念慈"),
    ("郭靖娶了哪位姑娘", "郭靖 黄蓉 妻子"),
    ("谁把杨过胳膊斩了", "杨过 郭芙 右臂"),
    ("黄蓉的生父", "黄蓉 黄药师 父亲"),
    ("郭靖的妈妈", "郭靖 李萍"),
    ("张无忌的干爹是谁", "张无忌 谢逊"),
    ("乔帮主的另一个名字", "乔峰 萧峰"),
    ("杨过的姑姑和他是啥关系", "小龙女 杨过 妻子"),
    ("胡斐是谁的儿子", "胡斐 胡一刀"),
    ("阿青出场于哪部作品", "阿青 越女剑"),
    ("越女剑的女主人公", "越女剑 阿青"),
    ("小宝娶了哪些人", "韦小宝 双儿 阿珂"),
    ("令狐冲的独孤九剑是谁教的", "令狐冲 风清扬 独孤九剑"),
    ("段誉学的轻功叫什么", "段誉 凌波微步"),
    ("六脉神剑中的大拇指对应哪一路", "六脉神剑 少商剑"),
    ("降龙十八掌最初共有几式", "降龙 二十八|廿八"),
    ("倚天宝剑中有哪本经书", "倚天剑 九阴真经"),
    ("屠龙宝刀藏着什么兵书", "屠龙刀 武穆遗书"),
    ("华山首次比武的胜者是谁", "王重阳 第一次华山论剑"),
    ("武当七侠中的老五", "武当 张翠山"),
    ("张无忌有哪些绝学", "张无忌 九阳 乾坤大挪移"),
    ("赵敏的爸爸叫什么", "赵敏 汝阳王"),
    ("哪位大侠担任红花会总舵主", "红花会 陈家洛"),
    ("郭靖夫妇有多少个孩子", "郭靖 郭芙 郭襄 郭破虏"),
    ("王语嫣母亲叫什么名字", "王语嫣 王夫人|李青萝"),
    ("连城诀讲的是谁的故事", "连城诀 狄云"),
    ("杨过最后自创了什么掌法", "杨过 黯然销魂掌"),
    ("林平之练的是什么剑法", "林平之 辟邪剑法"),
    ("谁和郭靖一起守襄阳", "郭靖 黄蓉 襄阳"),
    ("杨过和小龙女分别了多少年", "杨过 小龙女 十六年"),
]


def _hybrid_benchmark(kb, rounds):
    """完整混合检索，首题预热后按题库顺序重复，记录片段 ID 和分数以便对比。"""
    retriever.retrieve(PROBES[0][0], [kb], top_k=5)
    durations = []
    samples = {}
    for _ in range(rounds):
        for q, terms in PROBES:
            start = time.perf_counter()
            hits = retriever.retrieve(q, [kb], top_k=5)
            elapsed = (time.perf_counter() - start) * 1000
            durations.append(elapsed)
            rank = next((i for i, row in enumerate(hits, 1) if _hit(row["text"], terms)), None)
            keys = [(r.get("doc_id"), r.get("chunk_index"), r["score"]) for r in hits]
            sample = samples.setdefault(q, dict(hybrid=rank, top5=keys, hybrid_ms=[], stable=True))
            sample["hybrid_ms"].append(round(elapsed, 3))
            sample["stable"] &= keys == sample["top5"]
    return samples, round(statistics.median(durations), 3)


def _hit(text, terms):
    return all(any(t in text for t in term.split("|")) for term in terms.split())


def run(kb, model=None, *, rounds=1):
    col = chroma_client.get_client().get_collection(chroma_client._safe_collection_name(kb))
    data = col.get(include=["documents", "embeddings"])
    docs = data["documents"]
    assert docs
    vectors = (
        embedding.embed_texts(docs, model) if model else np.asarray(data["embeddings"], dtype=np.float32)
    )
    vectors = vectors / np.maximum(np.linalg.norm(vectors, axis=1, keepdims=True), 1e-9)
    # 保留纯向量查询原有计时含义。混合检索在独立循环中测量。
    rows = []
    for q, terms in PROBES:
        start = time.perf_counter()
        vec = embedding.embed_query(q, model)
        ms = round((time.perf_counter() - start) * 1000, 1)
        order = np.argsort(-(vectors @ vec))
        rank = next((n for n, i in enumerate(order, 1) if _hit(docs[i], terms)), None)
        rows.append(dict(query=q, terms=terms, rank=rank, hybrid=None, ms=ms))
    hybrid_ms = None
    if not model:
        hybrid, hybrid_ms = _hybrid_benchmark(kb, rounds)
        for row in rows:
            row.update(hybrid[row["query"]])
    covered = [x for x in rows if x["rank"]]
    summary = dict(
        chunks=len(docs),
        total=len(rows),
        covered=len(covered),
        top1=sum(x["rank"] == 1 for x in covered),
        top5=sum(x["rank"] <= 5 for x in covered),
        hybrid5=None if model else sum(bool(x["hybrid"]) for x in rows),
        median_ms=statistics.median(r["ms"] for r in rows),
        hybrid_median_ms=hybrid_ms,
        hybrid_rounds=0 if model else rounds,
        changed_top5=None if model else sum(not row["stable"] for row in rows),
    )
    print(summary)
    return dict(summary=summary, probes=rows)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--kb", default="金庸武侠知识库")
    p.add_argument("--model", help="可选。用候选模型重新编码全部文本，仅在内存中计算。")
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--rounds", type=int, default=1, help="混合检索轮数，每轮按同一顺序测试全部问题。")
    p.add_argument("--paraphrases", action="store_true", help="运行 tests/paraphrases.json 中的改写题。")
    a = p.parse_args()
    if a.paraphrases:
        path = Path(__file__).resolve().parents[1] / "tests" / "paraphrases.json"
        PROBES = json.loads(path.read_text(encoding="utf-8"))
    if a.rounds < 1:
        p.error("--rounds 至少为 1")
    try:
        result = run(a.kb, a.model, rounds=a.rounds)
        a.out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf8")
    finally:
        if chroma_client._client is not None:
            chroma_client._client.close()
