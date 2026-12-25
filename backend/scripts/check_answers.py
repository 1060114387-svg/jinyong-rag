"""整库回归。只在临时副本内创建测试会话，不调用外部模型。"""

from pathlib import Path
import os, sys, tempfile, secrets, sqlite3, json, subprocess, shutil
from contextlib import closing

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def main():
    # Windows 的向量库会持有文件句柄，先退出工作进程再删除临时目录。
    if len(sys.argv) == 1:
        with tempfile.TemporaryDirectory(prefix="jinyong-check-") as tmp:
            return subprocess.run([sys.executable, __file__, "--worker", tmp], cwd=ROOT).returncode
    if len(sys.argv) != 3 or sys.argv[1] != "--worker":
        raise SystemExit("用法 python scripts/check_answers.py")
    tmp = sys.argv[2]
    if Path(tmp).is_dir() and not any(Path(tmp).iterdir()):
        out = Path(tmp) / "qa.db"
        dbfile = ROOT / "storage/app.db"
        with closing(sqlite3.connect(f"{dbfile.as_uri()}?mode=ro", uri=True)) as orig, closing(
            sqlite3.connect(out)
        ) as copy:
            orig.backup(copy)
        os.environ.update(
            DATABASE_URL="sqlite:///" + out.as_posix(),
            LLM_ENABLED="false",
            LLM_API_KEY="",
            APP_SECRET_KEY=secrets.token_hex(32),
            HF_HUB_OFFLINE="1",
        )
        from app.core.config import get_settings
        from app.core.database import engine
        from app.main import app
        from app.core.security import create_token

        faq = json.loads((ROOT / "app/rag/facts/faq.json").read_text(encoding="utf8"))
        from fastapi.testclient import TestClient
        from app.rag import chroma_client

        cfg = get_settings().raw
        from app.core.config import resolve_storage_path

        source = Path(resolve_storage_path(cfg["storage"]["chroma_dir"]))
        target = Path(tmp) / "vectors"
        shutil.copytree(source, target)
        cfg["storage"]["chroma_dir"] = str(target)
        errors = []
        count = 0
        with TestClient(app) as c:
            c.headers["Authorization"] = "Bearer " + create_token(
                {"user_id": 1, "username": "admin", "role_id": 1}
            )
            items = c.get("/api/v1/kb").json()["data"]
            kid = next(k["id"] for k in items if k["name"] == "金庸武侠知识库")

            def ask(question, sid=None, **params):
                if not sid:
                    sid = c.post("/api/v1/chat/sessions", json={"kb_ids": [kid]}).json()["data"]["id"]
                resp = c.post(
                    f"/api/v1/chat/sessions/{sid}/messages", json={"question": question, **params}
                )
                resp.raise_for_status()
                return resp.json()["data"], sid

            for q, a in (faq["exact"] | faq["additional"]).items():
                data, _ = ask(q + "？")
                count += 1
                if a.strip() != data["answer"].strip() or not data["sources"]:
                    errors.append([q, a[:35], data["answer"][:55]])
            print("FAQ", count - len(errors), "/", count, flush=True)
            cases = json.loads((ROOT / "tests" / "acceptance.json").read_text(encoding="utf8"))
            for conversation in cases:
                sid = None
                for q, expected in conversation:
                    data, sid = ask(q, sid)
                    count += 1
                    if not all(key in data["answer"] for key in expected) or not data["sources"]:
                        errors.append([q, expected, data["answer"][:70]])
            print("All", count - len(errors), "/", count, flush=True)
            for x in errors[:35]:
                print(x)
        engine.dispose()
        if chroma_client._client:
            chroma_client._client.close()
        return int(bool(errors))


if __name__ == "__main__":
    raise SystemExit(main())
