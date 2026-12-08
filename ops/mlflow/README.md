# MLflow Observability（路径 A：零代码入侵）

把后端每一次 LLM 调用（OpenAI / Anthropic 兼容 SDK）的 trace 上报到远程
MLflow 服务器，**不修改任何业务代码**。

## 本地运行（非 Docker）

容器注入机制对本地 `deeptutor start` 不生效（没有挂载、没有容器环境变量），
改用启动脚本注入（仓库根目录执行）：

```bash
# Git Bash
bash ops/mlflow/deeptutor-traced.sh start

# PowerShell
powershell -File ops\mlflow\deeptutor-traced.ps1 start
```

脚本做的事：读取 `ops/mlflow/local.env`（凭据，已被 gitignore 的 `*.env`
规则覆盖）→ 注入 `DEEPTUTOR_MLFLOW_ENABLED` / `MLFLOW_TRACKING_*` 环境变量
→ 把 `ops/mlflow` 加到 PYTHONPATH → 启动 deeptutor。环境变量会被所有
子进程（后端、worker）继承，sitecustomize 在每个进程启动时自动生效。

前提：运行 deeptutor 的那个 Python 环境里已安装 `mlflow` 或
`mlflow-tracing`（全局 Python313 已装完整 mlflow；若用项目 `.venv`
运行，需 `.venv/Scripts/pip install mlflow-tracing`）。

验证：启动日志中出现
`[observability] MLflow tracing -> http://... experiment=deeptutor`
即成功；发起一次对话后到 MLflow UI 的 `deeptutor` 实验 → Traces 查看。

## Docker 部署（线上）

```
docker-compose.mlflow.yml（叠加文件）
  ├─ 环境变量 DEEPTUTOR_EXTRAS=observability
  │    → 容器启动时安装 mlflow-tracing（轻量客户端，8 个依赖）
  ├─ 单文件挂载 ./ops/mlflow/sitecustomize.py → /app/sitecustomize.py（只读）
  │    → /app 已在后端 PYTHONPATH 上（Dockerfile supervisord 配置）
  │    → 每个 Python 进程启动时自动导入并执行 mlflow.openai/anthropic.autolog()
  └─ MLFLOW_TRACKING_URI / USERNAME / PASSWORD → 指向远程 MLflow 服务器
```

`sitecustomize` 由 `DEEPTUTOR_MLFLOW_ENABLED` 门控，任何失败只打印到
stderr，绝不影响应用启动。覆盖了 uvicorn 主进程、turn engine 以及
isolated worker 子进程（它们都继承相同的 PYTHONPATH）。

> 为什么不直接设 PYTHONPATH 环境变量？Dockerfile 里 supervisord 的
> `[program:backend] environment=PYTHONPATH="/app"` 会覆盖容器级
> PYTHONPATH，所以采用挂载到 /app 的方式。

## 使用

1. `.env` 中配置（参考根目录 `.env.example` 的 MLflow 段）：

   ```
   MLFLOW_TRACKING_URI=http://202.182.118.153:5000
   MLFLOW_TRACKING_USERNAME=admin
   MLFLOW_TRACKING_PASSWORD=<密码>
   MLFLOW_EXPERIMENT_NAME=deeptutor
   ```

2. 叠加启动：

   ```bash
   python scripts/docker_compose.py -f docker-compose.yml -f docker-compose.mlflow.yml up -d
   ```

3. 验证：

   ```bash
   docker logs deeptutor 2>&1 | grep observability
   # 期望输出：
   # [observability] MLflow tracing -> http://202.182.118.153:5000 experiment=deeptutor
   ```

   然后在产品里发起一次对话，MLflow UI → Experiments → `deeptutor` →
   Traces 标签页即可看到每次 LLM 调用的 span（模型、消息、token 用量、
   延迟、错误）。

## 运维开关

| 目的 | 操作 |
|---|---|
| 临时关闭追踪 | `.env` 设 `DEEPTUTOR_MLFLOW_ENABLED=false`，`restart deeptutor` |
| 彻底移除 | 启动时不加 `-f docker-compose.mlflow.yml` |
| 降负载采样 | `MLFLOW_TRACE_SAMPLING_RATIO=0.1`（只追 10% 调用） |
| 更换实验 | 改 `MLFLOW_EXPERIMENT_NAME` 并重启 |

## 已知边界（路径 B 解决的问题）

- autolog 只有 SDK 粒度的扁平 span：**没有 agent 上下文**（哪个 agent、
  哪个 stage、属于哪一轮对话），多步 agent 链路在 UI 里无法自动串联。
  若需要完整调用树，后续落地"路径 B"（在 `services/llm/factory.py` 的
  单一汇聚点包一层 span，携带 agent_name / stage / trace_id）。
- 流式响应会被 autolog 包装 tee，实测开销约毫秒级；trace 上传为异步
  后台线程，不阻塞 LLM 调用。
- trace 内容包含消息文本。生产环境若涉及敏感数据，先在 MLflow 服务器侧
  控制访问权限，或开启采样。
