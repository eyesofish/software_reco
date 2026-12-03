# software_reco · 软件选型与检索推荐工作台

[English](README.md) · 简体中文 · [运行浏览器演示](#运行浏览器演示)

*团队要在一台离线的 Ubuntu 服务器上部署文档检索工具，该选哪个？* 你可以输入问题，也可以附上截图。工作台可以先停下来，请你确认影响选型的条件，再从知识库检索依据，并在对话中逐步输出推荐结果。

[![主分支后端 CI](https://github.com/eyesofish/software_reco/actions/workflows/ci.yml/badge.svg?branch=master)](https://github.com/eyesofish/software_reco/actions/workflows/ci.yml)
![React](https://img.shields.io/badge/UI-React-16647D) ![Spring Boot](https://img.shields.io/badge/API-Spring_Boot-42752A) ![FastAPI 和 LangGraph](https://img.shields.io/badge/Agent-FastAPI_%2B_LangGraph-116C64) ![PostgreSQL 17](https://img.shields.io/badge/Database-PostgreSQL_17-365E84)

![在离线 Ubuntu 选型对话中，用户可以查看并确认文档格式、GPU 可用性和索引规模三个子问题。](docs/assets/recommendation-confirmation.png)

*使用演示数据在 Chromium 中截取的 React 界面。用户可以先看系统准备研究哪些问题，再点 **Confirm and Continue** 继续。*

## 一次推荐如何完成

```mermaid
flowchart LR
    UI["React 聊天界面"] -->|提交或确认| S["Spring Boot"]
    S -->|执行或恢复任务| A["FastAPI + LangGraph"]
    S -->|会话和任务| P[("PostgreSQL 17")]
    A -->|语义检索| C[("Chroma")]
    A -->|关键词检索| E[("Elasticsearch")]
    A -.->|SSE 事件| S
    S -.->|SSE 事件| UI
```

Spring 管理会话、任务 ID 和持久化状态，LangGraph Agent 通过检索增强生成（RAG），用搜到的资料作为推荐依据。任务进入 `PENDING_CONFIRM` 时，React 展示待确认的子问题。执行中还缺少信息时，`PENDING_INPUT` 会打开澄清表单。进入 `GENERATING` 后，Spring 将 Agent 产生的流式事件转发给浏览器。

## 请求出错时，用户会看到什么？

| 场景 | 系统行为 | 回归测试 |
| --- | --- | --- |
| 同一条消息发了两次 | 同一用户用相同的 `X-Request-Id` 和内容重试，会得到原任务。沿用该 ID 但请求内容的哈希不同，服务端返回 HTTP 409。 | [Spring 请求重放](ollama_springboot/demo/src/test/java/com/example/demo/auth/BusinessAuthIntegrationTests.java#L150) |
| 点确认后断网 | 前端按原 `task_id` 查询状态。若查询也失败，用户恢复联网后可点 **Check confirmation status** 再查一次。后续补充说明如果未被接受，草稿仍可编辑并重试。 | [确认状态回查](ollama_springboot/ollama-gui-reactjs/src/pages/chat/useChatLogic.test.tsx#L228) · [Chromium 草稿恢复用例](ollama_springboot/ollama-gui-reactjs/e2e/chat_scenario.py#L154) |
| 一个汉字的 UTF-8 字节被分到了两个数据块 | 浏览器暂存未收全的字节，收到下一块后再解码，澄清问题可以完整显示。 | [SSE 解码测试](ollama_springboot/ollama-gui-reactjs/src/services/requester.test.ts#L94) |

## 运行浏览器演示

安装 Node.js、npm 和 Python 后，从仓库根目录执行以下命令。脚本会构建 React 应用，用模拟 API 在无头 Chromium 中操作实际页面。这个流程无需模型密钥、Docker 或后端服务。

```sh
cd ollama_springboot/ollama-gui-reactjs
npm install
python -m pip install playwright
python -m playwright install chromium
npm run test:ui
```

通过时终端会打印 **Both chat smoke viewports passed**，五张截图位于前端目录下的 `.runtime/ui-smoke/`。脚本在 **1440×900** 和 **768×900** 两个视口依次走过确认、回查失败、补充说明重试和最终回答，检查每一步的操作控件都在视口内且未被遮挡。

## 连接真实模型

1. 从仓库根目录将 `fastapi_demo/.env.example` 复制为 `fastapi_demo/.env`。填写对话模型的 `OPENAI_BASE_URL`、`OPENAI_API_KEY` 和 `LLM_MODEL`。若沿用示例中的 `EMBEDDING_PROVIDER=local`，填写 `EMBEDDING_LOCAL_BASE_URL`、`EMBEDDING_LOCAL_MODEL`，并按服务要求设置 `EMBEDDING_LOCAL_API_KEY`。两个端点都需要**从 FastAPI 容器内可达**。在 Docker Desktop 下，可以用 `host.docker.internal` 访问宿主机上运行的服务。若要上传截图，还需配置支持图像输入的端点（`VISION_BASE_URL`、`VISION_MODEL` 和对应凭据）。[环境变量模板](fastapi_demo/.env.example)
2. 知识库初始为空。想验证检索效果，可以先写一份简短的 Markdown 文档对比两个候选工具，启动前放入 `fastapi_demo/ingest_docs/`。安装 Docker Compose 和 Python 后，生成本地演示凭据并启动服务。

   ```sh
   python scripts/init_auth_demo.py
   docker compose up --build
   ```

3. 打开聊天页，以 `alice` 登录，密码取自 `.runtime/auth-demo.env` 中的 `DEMO_ALICE_PASSWORD`。现在可以输入你的部署条件，让系统推荐检索工具。[打开本地聊天页](http://localhost:3000)

## 验证工程行为

| 检查项 | 执行位置和前提 | 命令 |
| --- | --- | --- |
| React 状态、组件与 SSE 解码（8 组 Jest 套件，35 项测试） | `ollama_springboot/ollama-gui-reactjs/`，先运行 `npm install` | `npm test -- --watchAll=false --runInBand` |
| Python 离线检查，包括 Ruff 和 pytest | `fastapi_demo/`，Python 3.11 | 依次执行 `python -m pip install -r requirements.txt`、`python -m pip install -e ".[dev]"`、`python -m evaluation.local_checks` |
| Spring 集成测试 | `ollama_springboot/demo/`，JDK 21 和 Maven | `mvn -B verify` |

GitHub Actions 执行 Python 和 Java 检查，并在 PostgreSQL 17 上单独运行 Spring 验收套件。上面的 Jest 和 Chromium 命令可在本地运行。[CI 工作流](.github/workflows/ci.yml)

手动启动、鉴权、API 端点和检索评测的完整说明见[英文运行手册](docs/runbook.md)。
