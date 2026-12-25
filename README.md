# 金庸武侠知识问答系统

> **仅限非商业用途，禁止未经授权的商业使用。** 代码采用 [PolyForm Noncommercial 1.0.0](LICENSE)。商业使用须另行获得权利人授权。

这个中文 RAG 应用可以回答人物关系、武功传承和作品背景等问题。用户能在回答下查看引用的文档片段、生成方式和模型调用情况。

例如，先问“郭靖的妻子是谁？”，再追问“那她的父亲是谁？”。系统结合上一轮对话识别“她”指黄蓉，在当前有权访问的知识库里重新检索，并展示支持回答的片段。若提问要求某回原文，而库中只有人物简介，系统会提示缺少对应章节的依据。

## 系统如何工作

~~~mermaid
flowchart LR
    A[上传文档] --> B[解析与分块]
    B --> C[BGE 中文向量]
    C --> D[(Chroma)]
    E[用户提问] --> F[权限检查与指代消解]
    F --> G[向量与关键词检索]
    D --> G
    G --> H[去重、重排与证据筛选]
    H --> I[可选的 GLM 生成]
    I --> J[引用和内容校验]
    H --> K[本地抽取或提示资料不足]
    J -->|校验通过| L[回答、来源与调用记录]
    J -->|重试后仍失败| K
    K --> L
~~~

- **知识库**支持 TXT、Markdown、DOCX 和可提取文本的 PDF。Markdown 按标题分块，其他文本按中文标点递归拆分。文档可预览、编辑和回滚。
- **检索**结合语义相似度、关键词、人物别名和标题信息。使用相同模型查询多个库时，单次请求复用问题向量。
- **生成**可连接兼容 Chat Completions 的服务。模型返回答案和引用编号，服务端核对片段、部分人物关系及章节原句。可纠正的错误在时间允许时重试一次。
- **权限与追踪**通过角色和按库授权限制读写。对话页区分模型生成、本地抽取和证据不足，记录模型调用次数、耗时和服务商返回的 Token 用量。

## 快速启动

默认在本机运行，关闭外部大模型调用。**本地抽取也需要向量模型**，首次建立索引时需要联网下载 BGE 权重，后续使用本机缓存。仓库不包含预建数据库、模型权重或可直接登录的默认密码。

### 方式一 · Docker Compose

在项目根目录将 `.env.example` 复制为 `.env`。填写 `INITIAL_ADMIN_PASSWORD` 和 `APP_SECRET_KEY`，两者使用不同的值。管理员密码至少 12 个字符，最多 72 个 UTF-8 字节。可通过以下命令生成随机签名密钥。

~~~sh
python -c "import secrets; print(secrets.token_urlsafe(48))"
~~~

启动前后端。

~~~sh
docker compose up --build -d
docker compose logs -f backend
~~~

浏览器打开 [对话页](http://127.0.0.1:5180)，用 `admin` 和自己设置的密码登录。后端提供 [API 文档](http://127.0.0.1:8010/docs) 和 [健康检查](http://127.0.0.1:8010/api/v1/health)。运行数据保存在 Docker 命名卷中，停止服务可执行 `docker compose down`。

### 方式二 · 本地开发

使用 Python 3.12、Node.js 22 或 24 和 npm。在项目根目录打开两个终端。下面使用 PowerShell 7，密码通过交互输入。直接运行 Python 时请设置进程环境变量，根目录的 `.env` 由 Compose 读取。

**终端一**运行后端。

~~~powershell
cd backend
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
$env:INITIAL_ADMIN_PASSWORD = Read-Host "输入首次启动的管理员密码" -MaskInput
$env:APP_SECRET_KEY = python -c "import secrets; print(secrets.token_urlsafe(48))"
.\.venv\Scripts\python.exe run.py
~~~

**终端二**运行前端。

~~~sh
cd frontend
npm ci
npm run dev
~~~

打开 [本地页面](http://127.0.0.1:5180)。管理员密码只在创建账号时读取，重启不会覆盖已有密码。重新生成 `APP_SECRET_KEY` 会使已有登录令牌失效。开发服务默认绑定本机回环地址。

## 导入示例资料

1. 登录管理员，在「知识库管理」中创建 `金庸武侠知识库`，保留默认模型 `BAAI/bge-small-zh-v1.5`。
2. 进入「管理文档」，点击「上传文档」，一次选择 [knowledge_base](knowledge_base) 中的 8 个 Markdown 文件。保留默认分块参数，等待向量生成完成。
3. 返回「对话机器人」，新建会话并选中这个库。试问“杨过和郭靖的父亲分别是谁？”或“乔峰还叫什么名字？”。
4. 若使用普通账号，先由管理员在知识库卡片上点击「授权」，分配对应账号的读取权限。

示例资料包含作品主题、人物、门派、武功和常见问答等整理条目。使用默认参数导入后应有 996 个分块。已有数据可通过 `backend/scripts/audit_library.py` 检查。更换向量模型后需使用匹配的索引，建议单独建库验证。

## 接入大模型

| 环境变量 | 用途 |
| --- | --- |
| `INITIAL_ADMIN_PASSWORD` | 初次建库时创建管理员，无预设密码 |
| `APP_SECRET_KEY` | JWT 签名密钥。直接运行且留空时使用进程内随机值 |
| `LLM_ENABLED` | 设为 `true` 启用在线生成，默认为 `false` |
| `LLM_API_KEY` | 模型服务密钥。缺少密钥时采用本地处理 |
| `LLM_BASE_URL` / `LLM_MODEL` | 聊天接口地址和模型名，示例为智谱接口和 `glm-4-flash` |

默认参数见 [defaults.yaml](backend/config/defaults.yaml)。管理页面保存的配置写入 `backend/storage/config.yaml`。进程环境变量优先，修改后重启后端。Compose 用户更新 `.env` 后运行 `docker compose up -d`。

**数据流向**　启用在线生成后，问题、筛选出的资料片段和必要的对话历史可能会发送给所配置的模型服务商，并可能产生费用。请先确认资料可以外发。管理员可管理接口地址和文档访问权限，只应把管理员权限交给可信用户。请勿将密钥写入仓库或提交运行目录。

## 测试与评估

后端使用已安装 `requirements-dev.txt` 的 Python 环境，在 `backend` 目录执行。自动化测试使用临时数据库和模拟的模型接口。

~~~sh
python -m pytest -q
~~~

前端在 `frontend` 目录执行。

~~~sh
npm test
npm run build
~~~

使用本地开发方式导入示例库后，先停止后端，避免同时占用本地向量目录。在 `backend` 目录运行以下脚本。结果保存在已忽略的 `storage` 目录。

~~~sh
python scripts/audit_library.py
python scripts/benchmark_retrieval.py --out storage/retrieval.json
python scripts/benchmark_retrieval.py --paraphrases --out storage/paraphrases.json
python scripts/check_answers.py
~~~

- 检索脚本在同一个库上比较纯向量检索和混合检索。包含 30 道基础题和 24 道改写题。前五条中至少有一个片段包含所有预期词组才算命中。
- 离线回归在临时数据库和向量目录副本中运行，核对 290 条常见问答和 35 条基础问法及追问的答案与出处。
- 题目基于示例资料设计，部分参与过调试。上述评估仅衡量固定语料上的检索命中和离线程序行为，无法推断开放问答的准确率。校验规则也不能保证模型的每项推断都正确。

## 代码导航

| 路径 | 内容 |
| --- | --- |
| [backend/app/api](backend/app/api) | FastAPI 路由、文档管理、会话、权限和日志 |
| [backend/app/rag](backend/app/rag) | 文档解析、分块、FastEmbed 向量化、Chroma 检索和模型接口 |
| [backend/app/services/chat](backend/app/services/chat) | 多轮上下文、证据筛选、回答校验、本地抽取和回退 |
| [backend/app/models](backend/app/models) | SQLAlchemy 模型，默认使用 SQLite |
| [frontend/src](frontend/src) | Vue 3、Vue Router、Element Plus、Axios 和多会话状态管理 |
| [backend/scripts](backend/scripts) | 示例文档生成、索引检查与检索评估 |

## 使用许可与资料边界

**禁止未经授权的商业使用。** 本仓库中有权许可的原创代码及整理内容适用 [PolyForm Noncommercial License 1.0.0](LICENSE)。非商业学习、研究、修改和再分发须遵守许可条款，再分发时保留许可文本或许可链接及相应声明。商业授权请另行联系权利人。具体授权范围以许可证原文为准。

本项目为独立的技术实践，与原著作者、出版方和模型服务商没有官方关联。示例知识库包含简短的作品资料和问答整理，未收录小说全文。对版本、原文或章节有严格要求时，请核对合法来源。原著、第三方组件、模型权重和外部服务的权利归各自权利人所有，分别适用相应条款。
