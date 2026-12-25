"""在空的向量目录中完整重建，避免覆盖正在使用的集合。"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.core.database import SessionLocal
from app.api.documents import _build_vectors, _upload_dir
from app.rag import chroma_client, splitter, parser
from app.models import KnowledgeBase

if __name__ == "__main__":
    if chroma_client.get_client().list_collections():
        raise RuntimeError("请先将 storage.chroma_dir 指向新的空目录")
    with SessionLocal() as db:
        for kb in db.query(KnowledgeBase):
            for d in kb.documents:
                path = Path(_upload_dir()) / Path(d.file_path).name
                text = parser.parse_file(str(path))
                split = splitter.split_markdown if d.format == "md" else splitter.split_text
                chunks = split(text, d.chunk_size, d.chunk_overlap)
                if len(chunks) != d.chunk_count:
                    raise RuntimeError(f"{d.name} 分块数量与数据库不一致")
                _build_vectors(kb.name, kb.embedding_model, d.id, d.name, d.format, chunks)
                print(d.name, len(chunks), flush=True)
            print(kb.name, chroma_client.count_vectors(kb.name))
