# 运行 GovAgent

按[首页](../README.md)安装 Python 3.12 环境，在仓库根目录执行以下命令。工作台和命令行调用同一个 `run_episode`，每题独立运行。

## 离线模式

| 操作 | 命令 |
|---|---|
| 打开工作台 | `python run_app.py` |
| 仅监听指定本机端口 | `python run_app.py serve --port 8601` |
| 演示两个地区的柱状图 | `python -m govagent demo --case compare` |
| 比较 v1.1 的四组 | `python -m govagent demo --version 1.1 --all-modes` |
| 运行全部案例 | `python -m govagent demo --suite` |
| 查看命令行选项 | `python -m govagent demo --help` |

案例名为 `small`、`compare`、`series`、`ambiguity`、`item`。离线模式每次在系统临时目录新建一份虚构数据，结束后清理。它忽略机器上 EduTA 配置的业务库和模型。合成数据的指标定义来自本仓库，学校为虚构实体。浏览器首次打开会自动运行一个离线案例。

## 模型模式

适用于支持 Chat Completions 和函数调用的本地服务或授权提供商。配置由启动进程读取，GovAgent 不导入 EduTA 的本机凭据。请先确认数据发送权限、费用和可用上下文长度。

| 环境变量 | 取值 |
|---|---|
| `GOVAGENT_BASE_URL` | 含版本前缀的 API 根地址，程序会补上 `/chat/completions`。远端使用 HTTPS，本机环回地址也支持 HTTP |
| `GOVAGENT_MODEL` | 服务实际提供的模型标识。实验记录还应注明精度、版本与推理参数 |
| `GOVAGENT_API_KEY` | 非环回服务必填。只在当前进程或安全的密钥管理器中设置，避免写入仓库、命令历史或截图 |

下例假定本机已有无需密钥的兼容服务。模型名称需要替换。命令会向该服务发送问题、工具定义、返回的证据和必要的修订上下文。

```powershell
$env:GOVAGENT_BASE_URL = "http://127.0.0.1:8000/v1"
$env:GOVAGENT_MODEL = "your-local-model"
python -m govagent ask "示例市 2023 年城区小学的基础设施平均分是多少？" --version 1.2 --live
```

`python run_app.py --live` 启动模型工作台。每次提交前需勾选确认，页面加载时不会发模型请求。页面只监听 `127.0.0.1`，接口要求同源会话和 CSRF 令牌。请勿转发到公网。

`--live` 允许发送到指定模型服务。仍默认使用合成数据。自有数据需额外提供 `--dataset private/research_dataset.json`，格式见[数据接口](DATA.md)。每个进程固定使用一份数据，切换时请重新启动。

## 批量实验

[示例题目](../examples/questions.jsonl)采用 UTF-8 JSON Lines，每行只允许 `id` 和 `question`。标识使用 1–64 位英文字母、数字、下划线或短横线，忽略大小写后必须唯一。程序拒绝附带评分、参考答案或额外字段的行。也请检查问题正文，避免把参考答案放入问题本身。

```powershell
python -m govagent batch examples/questions.jsonl --repeat 3 --all-modes --version 1.2 --live
```

上例计划运行 2 × 3 × 4 = 24 个独立任务。每个任务可能需要多次模型请求。`--repeat` 默认 1，最大 3。只跑一组可将 `--all-modes` 换成 `--mode GovAgent_AuditOnly`。

## 记录与故障处理

命令行运行目录为 `output/govagent/<run>/`。`run.json` 记录数据标识、任务数、已完成的回执与状态。工作台每次提交单独创建一个运行目录。两种入口都写入 `<mode>/run<repeat>/<id>/`。

| 文件 | 内容 |
|---|---|
| `result.json` | 原始工具动作、初稿、报告要求、审计和最终答复。字段随实验组变化 |
| `visible_answer.txt`、`blind_visible_answer.txt` | 可见答复与屏蔽系统标识后的文本。盲化文本仍可能含敏感业务数据 |
| `calls.json` | 请求摘要、阶段、耗时、HTTP 状态和服务返回的 token 计数。未提供用量时记为 0，不能据此结算费用 |
| `receipt.json` | 模型轮次、真实 API 次数、首轮摘要、审计状态、产物哈希与相对目录 |
| `charts/` | 成功渲染并保存的 PNG |

状态 `EXECUTED`、`CLARIFY` 和 `UNANSWERABLE` 分别表示模型报告已执行、需要澄清或无法作答。`FAIL` 表示执行或协议错误，`NE` 表示服务请求或响应异常。`audit_final` 为 `null` 时未进行最终审计。执行完成与通过外部评审是两个独立结论。

遇到 `NE`、`FAIL` 或传输状态不明时，批处理写回已有记录并停止，不自动重发。若 `transport_uncertain` 为真，先核对服务方请求记录与用量。异常中断后请检查仍标为 `running` 的目录。排除已完成或状态不明的任务后，使用新输入重新运行。不要用新结果覆盖失败回执。

## 验收

在全新克隆中运行[首页测试命令](../README.md#开发验证)。如 PowerShell 禁止激活脚本，可直接将 `python` 替换为 `.\.venv\Scripts\python.exe`。浏览器检查时应能切换四组、三种版本，查看证据和工具记录，并从“两地对比”下载能解码的柱状图。
