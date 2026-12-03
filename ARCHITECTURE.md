# 软件推荐仓库的核心链路与外部依赖

用户在 React 聊天页提问。Spring 决定问题属于哪个会话，记录用户消息和推荐任务，然后把需要模型处理的问题交给 FastAPI。FastAPI 负责检索和生成，浏览器看到的任务终态由 Spring 写入业务库后发回。追查一次“答案消失”时，先用 `task_id` 查 Spring 的任务和消息，再用该任务的 `fastapi_session_id` 查 Python 的会话和图检查点。[聊天受理](ollama_springboot/demo/src/main/java/com/example/demo/controller/ChatController.java#L240) · [终态提交](ollama_springboot/demo/src/main/java/com/example/demo/conversation/service/RecommendTaskStateService.java#L246)

## 服务与入口

统一启动脚本选择 `ollama_springboot/ollama-gui-reactjs`、`ollama_springboot/demo` 和 `fastapi_demo/app/main.py`。Compose 的三个对外端口分别是 3000、8080、8000。`react_frontend/`、`spring_proxy/` 和 `fastapi_demo/main.py` 组成另一套流式示例，其入口是 `GET /proxy/chat/stream` 和 `GET /api/chat/stream`。主界面发送消息用的是 **POST**。[启动脚本](start-all.ps1#L114) · [Compose](docker-compose.yml#L37) · [示例代理](spring_proxy/src/main/java/com/example/controller/StreamController.java#L20) · [示例 Python 服务](fastapi_demo/main.py#L113)

| 服务 | 方法与路径 |
| --- | --- |
| [Spring 身份](ollama_springboot/demo/src/main/java/com/example/demo/auth/AuthController.java#L17) | `POST /api/auth/login`，`GET /api/auth/me`。业务请求携带 Bearer JWT。健康检查为 `GET /actuator/health`。 |
| [Spring 聊天](ollama_springboot/demo/src/main/java/com/example/demo/controller/ChatController.java#L111) | `POST /api/chat`、`/api/chat/stream`、`/api/chat/confirm`、`/api/chat/confirm/stream`。 |
| [Spring 会话](ollama_springboot/demo/src/main/java/com/example/demo/conversation/controller/ConversationController.java#L27)与[事实](ollama_springboot/demo/src/main/java/com/example/demo/conversation/controller/SessionStateController.java#L26) | `GET/POST /api/conversations`，`PATCH/DELETE /api/conversations/{id}`，`GET/PUT /api/session-state/{conversationId}`。 |
| [Spring 任务](ollama_springboot/demo/src/main/java/com/example/demo/controller/RecommendTaskController.java#L48) | 前缀 `/api/v1`。POST 包括 `/conversations`、`/recommend`、`/recommend/stream`、`/recommend/confirm`、`/recommend/confirm/stream`、`/recommend/clarify`、`/recommend/clarify/stream`、`/recommend/tasks/{taskId}/cancel`。GET 包括 `/tasks/{taskId}`、`/conversations/{conversationId}/tasks`、`/recommend/task/{taskId}`。 |
| [Spring 素材](ollama_springboot/demo/src/main/java/com/example/demo/controller/AssetProxyController.java#L34) | `GET /api/v1/assets/{*assetPath}`，转发图片等检索素材。 |
| [FastAPI 推荐与数据](fastapi_demo/app/api/v1/routes.py#L160)、[路由与恢复](fastapi_demo/app/api/v1/routing_api.py#L98) | 前缀 `/api/v1`。POST 包括 `/recommend`、`/recommend/stream`、`/recommend/confirm`、`/recommend/confirm/stream`、`/recommend/clarify`、`/recommend/clarify/stream`、`/recommend/cancel`、`/routing/resolve`、`/routing/shadow`、管理用的 `/initialize-db`。另有 `GET/PUT /session-state/{session_id}`、`GET /assets/{asset_path:path}`。Spring 调用时带 `X-API-Key`。 |
| [FastAPI 探活](fastapi_demo/app/main.py#L86) | `GET /`、`GET /health`。健康接口直接返回进程状态，模型、索引及其他下游的可用性需要单独验证。 |

后台有三个值得定位的入口。

- **应用启动。** Spring 通过 Flyway 迁移业务库并初始化演示用户。FastAPI 的 lifespan 检查服务密钥，打开会话和已启用的记忆存储，扫描文档和图片发布知识库版本，然后按配置同步 Elasticsearch 关键词索引。[数据库迁移](ollama_springboot/demo/src/main/resources/db/migration) · [演示用户](ollama_springboot/demo/src/main/java/com/example/demo/auth/DemoUsers.java#L22) · [Python 启动逻辑](fastapi_demo/app/core/startup.py#L106) · [文件入库](fastapi_demo/app/api/v1/startup_ingest.py#L392)
- **任务维护。** Spring 每轮结束 10 秒后检查一次心跳停滞或已到期的执行中任务。非流式确认分支还会在进程内线程池调用 Agent，并为该次执行更新心跳。[定时检查与异步确认](ollama_springboot/demo/src/main/java/com/example/demo/conversation/service/RecommendTaskStateService.java#L652)
- **影子路由。** FastAPI 用有界的进程内队列和后台线程评估候选路由。当前主服务源码未发现 Kafka、RabbitMQ 等独立消息消费者。[影子队列与工作线程](fastapi_demo/software_recommend_system/routing_shadow.py#L54)

## 发送一条推荐请求

1. **浏览器标记本次提交。** `useChatLogic` 中的 `submitTurn` 调用 `prepareChatSubmission`，为未获确认的同一提交复用请求 ID，再经 `streamChatRequester` 发送 `POST /api/chat/stream`。`X-Request-Id` 标记一次提交，`conversation_id` 标记一个会话，`task_id` 标记这次服务端任务。[提交处理](ollama_springboot/ollama-gui-reactjs/src/pages/chat/useChatLogic.ts#L545) · [请求 ID](ollama_springboot/ollama-gui-reactjs/src/services/chatSubmission.ts#L55)
2. **Spring 受理并提交事务。** `chatStream → routeAndPrepare → prepareChat`。先查重并决定会话归属。归属有歧义时可以先返回 `routing_clarification`。受理时在同一事务预留请求键、创建 `GENERATING` 任务、写用户消息、更新提取到的事实，再将请求键绑定到任务。`chat_submissions` 的主键为 `(owner_user_id, request_id)`；同一用户重复发送相同内容可重放原任务，带同一键更换内容会得到 409。[受理事务](ollama_springboot/demo/src/main/java/com/example/demo/controller/ChatController.java#L308) · [数据库约束](ollama_springboot/demo/src/main/resources/db/migration/V6__chat_submissions.sql#L1)
3. **FastAPI 检索与生成。** 常规推荐在受理提交后同步事实，再调 `POST /api/v1/recommend/stream`。Python 固定本轮知识库版本、写入自己的会话历史，以 `session_id` 作为 LangGraph 的 `thread_id`。图先做查询归一化和模式选择。RAG 分支经过技能选择、规划、子问题、按策略确认、检索和证据评估，然后生成答案。直接回答和绘图各有分支。Spring 能用本地事实回答的问题可以在受理阶段完成。[Spring 外部调用](ollama_springboot/demo/src/main/java/com/example/demo/controller/ChatController.java#L260) · [FastAPI 流入口](fastapi_demo/app/api/v1/routes.py#L292) · [图与条件边](fastapi_demo/software_recommend_system/rag_agent.py#L202) · [多路检索](fastapi_demo/software_recommend_system/retriever.py#L824)
4. **Spring 落终态，页面显示结果。** Python 通过 SSE 发回进度、文本及结果。`ChatRelay.commitAndSend → applyStreamEvent` 把任务终态和可保存的助手答复放在同一事务，提交后再发终帧。成功或部分完成分别对应 `DONE`、`INCOMPLETE`。页面先拼接 token，再用终帧更新答案。若重放时任务仍在运行，页面会按 `task_id` 轮询；打开缺少内存快照的会话则先查一次任务列表。启用自动保存时，聊天记录也写入按用户隔离的浏览器本地存储。[提交后发送](ollama_springboot/demo/src/main/java/com/example/demo/controller/ChatController.java#L525) · [任务与消息写入](ollama_springboot/demo/src/main/java/com/example/demo/conversation/service/RecommendTaskStateService.java#L246) · [重放轮询](ollama_springboot/ollama-gui-reactjs/src/services/requester.ts#L466) · [浏览器保存与恢复](ollama_springboot/ollama-gui-reactjs/src/pages/chat/useChatLogic.ts#L658)

## 暂停后确认或补充输入

| Agent 需要什么 | 从浏览器到恢复执行 |
| --- | --- |
| 用户确认检索子问题 | Python 发 `awaiting_confirmation` → Spring 把子问题和 `PENDING_CONFIRM` 写入任务 → 页面提交 `POST /api/chat/confirm/stream` → Spring 找回任务、校验归属并转入 `GENERATING` → FastAPI 校验该会话的等待类型，用 `Command(resume=...)` 从同一检查点继续。[Spring 确认](ollama_springboot/demo/src/main/java/com/example/demo/controller/ChatController.java#L436) · [Python 恢复](fastapi_demo/app/api/v1/routes.py#L618) |
| 用户补充任务信息 | Python 发 `awaiting_input` → Spring 把 `pending_input` 和 `PENDING_INPUT` 写入任务 → 页面带 `task_id`、`clarification_id` 和回答提交 `POST /api/v1/recommend/clarify/stream`。Spring 暂存本次恢复标识，收到 Python 的 `resume_accepted` 才确认受理。若受理前失败，可还原原等待项。等待中的任务也可通过取消入口转为 `CANCELLED`。[Spring 恢复与回退](ollama_springboot/demo/src/main/java/com/example/demo/controller/RecommendTaskController.java#L313) · [恢复标识与任务状态](ollama_springboot/demo/src/main/java/com/example/demo/conversation/service/RecommendTaskStateService.java#L470) · [Python 检查点校验](fastapi_demo/app/api/v1/routing_api.py#L250) |

## 数据落点与外部依赖

| 组件 | 负责的数据和启用条件 |
| --- | --- |
| Spring Data JPA / Flyway | 默认配置用 H2 内存库，Compose 启用 PostgreSQL。`app_users`、`conversations` 定义身份和归属，`conversation_messages`、`conversation_facts` 记录对话，`chat_submissions` 记录提交与任务的映射，`recommend_tasks` 保存状态、待补信息、最终结果和结果元数据。[数据库配置](ollama_springboot/demo/src/main/resources/application.yml#L7) · [迁移 V1–V8](ollama_springboot/demo/src/main/resources/db/migration) |
| Python SQLite / LangGraph | `agent_session_state` 存 Agent 侧事实和消息，`agent_layered_memory` 存分层记忆。图检查点另有 SQLite 文件；SQLite 检查点不可用时会回退到内存，这种配置下重启会丢失任务恢复点。[会话行存储](fastapi_demo/software_recommend_system/session_rows.py#L35) · [Compose 卷与路径](docker-compose.yml#L49) · [检查点选择](fastapi_demo/software_recommend_system/rag_agent.py#L137) |
| Chroma / 知识库文件 / Elasticsearch | Chroma 持久化文档向量，SQLite 清单记录快照和版本成员，版本化素材保存在文件系统。Elasticsearch 提供默认启用的关键词召回；关键词索引启动同步失败时，其余检索通道仍可执行。[快照清单](fastapi_demo/software_recommend_system/kb_versions.py#L53) · [关键词同步](fastapi_demo/software_recommend_system/ingestion/sync_keyword_index.py#L23) |
| 生成、路由及嵌入模型 | 生成使用 OpenAI 兼容接口；普通问答模型、可选视觉或绘图模型由配置指定。文本嵌入可选 DashScope、兼容服务或本地模型。模式路由器有单独的端点，候选会话归属判断另可用 Jev。源码默认使用影子模式，动态图默认关闭。部署环境可覆盖这些值。[模型与路由配置](fastapi_demo/app/core/config.py#L30) · [嵌入实现](fastapi_demo/software_recommend_system/ingestion/embedder.py) · [路由部署样例](routing.env.example#L3) |
| 条件启用的检索与观测 | Tavily 为满足联网策略的请求提供搜索；原生图片向量、模型重排、LangSmith 追踪由配置启用。常规聊天无需逐一访问这些服务。[检索开关](fastapi_demo/app/core/config.py#L125) · [Tavily 调用](fastapi_demo/software_recommend_system/tools.py#L429) · [观测配置](fastapi_demo/app/core/config.py#L218) |

## 第一处值得拆的事务

**同步推荐持有数据库事务等待 HTTP。** `POST /api/chat` 的普通推荐分支和 `POST /api/v1/recommend` 都调用 `@Transactional createRecommendTask`。对已有会话，它先取得写锁，再调用 `FastApiClient.recommend`，收到响应或异常后才写入任务。阻塞客户端的连接超时为 3 秒，读超时为 310 秒。现有代码可以确认锁的作用域；生产环境的锁等待时长和连接池占用量需要测量。[同步实现](ollama_springboot/demo/src/main/java/com/example/demo/conversation/service/RecommendTaskStateService.java#L135) · [会话锁](ollama_springboot/demo/src/main/java/com/example/demo/conversation/repository/ConversationRepository.java#L15) · [HTTP 超时](ollama_springboot/demo/src/main/java/com/example/demo/config/AppConfig.java#L22)

流式路径已有一个对照实验。模拟 Agent 在收到事实同步请求时，通过第二个数据库连接立即锁定同一会话，并读取已提交的任务。本次在 H2 内存库和本地模拟 Agent 上执行了 6 个 Spring 集成用例，全部通过。覆盖同键重放、运行中重试、提前结束保留部分答案、终态写失败回滚助手消息、远程同步期间第二连接取锁、澄清恢复原任务。本次验证范围为 Spring 边界。PostgreSQL 锁等待和真实模型的响应时间仍需另行测量。[集成测试](ollama_springboot/demo/src/test/java/com/example/demo/auth/BusinessAuthIntegrationTests.java#L150) · [第二连接验锁](ollama_springboot/demo/src/test/java/com/example/demo/auth/BusinessAuthIntegrationTests.java#L242)
