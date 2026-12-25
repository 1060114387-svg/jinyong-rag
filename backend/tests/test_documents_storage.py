"""上传文件存储路径的回归测试（不再把用户文件名拼进路径）。"""
import os
from pathlib import Path
from uuid import uuid4

from app.api import documents


def test_new_stored_path_only_uses_upload_dir_and_suffix():
    path = Path(documents._new_stored_path(".md"))
    upload_dir = documents._upload_dir()
    assert path.parent == Path(upload_dir)
    assert path.suffix == ".md"
    assert os.path.dirname(str(path)) == upload_dir
    # 随机名，每次不同
    assert path != Path(documents._new_stored_path(".md"))


def test_remove_file_quietly_tolerates_missing_file():
    missing = Path(documents._upload_dir()) / "does-not-exist.txt"
    documents._remove_file_quietly(str(missing))  # 不应抛错
    assert not missing.exists()


def test_rename_collection_keeps_vectors():
    """知识库重命名后原有向量必须迁移到新的 collection，不能丢。"""
    from app.rag import chroma_client

    old = f"rename-old-{uuid4().hex[:8]}"
    new = f"rename-new-{uuid4().hex[:8]}"
    try:
        chroma_client.upsert_vectors(
            old,
            ["1", "2"],
            [[0.1, 0.2, 0.3], [0.3, 0.2, 0.1]],
            ["第一个文本块", "第二个文本块"],
            [{"doc_id": 1, "chunk_index": 0}, {"doc_id": 1, "chunk_index": 1}],
        )
        assert chroma_client.count_vectors(old) == 2
        chroma_client.rename_collection(old, new)
        assert chroma_client.count_vectors(new) == 2
        assert chroma_client.count_vectors(old) == 0
        got = chroma_client.get_or_create_collection(new).get(include=["documents"])
        assert set(got["documents"]) == {"第一个文本块", "第二个文本块"}
    finally:
        chroma_client.delete_collection(old)
        chroma_client.delete_collection(new)
