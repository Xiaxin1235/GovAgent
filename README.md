# GovAgent

**GovAgent Links Tool Results to Reporting Rules for School Statistics**

GovAgent connects the statistics returned by tools to the reporting rules that apply to each answer. It records the evidence, checks a draft and allows at most one revision. The default demo runs offline on fictional schools.

学校统计中，算对均分只是第一步。比如，一项地区均值只覆盖两所学校，报告还应交代样本量，并提醒读者公开均值可能暴露单校得分。GovAgent 从本次工具结果提取这些要求，保留初稿、核对依据和修订记录，让读者能追溯结论。

[运行与模型配置](docs/RUNNING.md) · [方法与代码](docs/ARCHITECTURE.md) · [数据接口](docs/DATA.md) · [实验与评分](evaluation/README.md) · [EduTA 历史对照](docs/EDUTA.md)

![GovAgent 离线工作台展示两所虚构学校的均分、两条报告提醒和修订结果](docs/govagent-demo.png)

## 五分钟运行

使用 Python 3.12，在仓库根目录运行。默认无需模型密钥、真实数据或 GPU。以下命令使用 Windows PowerShell。

```powershell
git clone https://github.com/Xiaxin1235/GovAgent.git
cd GovAgent
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python run_app.py
```

浏览器会打开 [本机工作台](http://127.0.0.1:8600)。只启动服务可用 `python run_app.py serve --port 8600`。在 macOS 或 Linux 上，用 `python3.12 -m venv .venv` 和 `source .venv/bin/activate` 创建并启用环境。中文图表需要可用的中文字体。

默认选中“小样本披露”。在虚构数据上，工具查到 2 所城区小学，基础设施平均分为 57.00。脚本有意在初稿中遗漏两项提醒。切换到“仅工具反馈”或关闭审计的对照组，就能看到初稿与完整组的差别。选择“两地对比”可下载 PNG。每次运行可导出报告和 JSON。

## 从命令行比较

```bash
python -m govagent demo --case small
python -m govagent demo --suite --all-modes --version 1.2
python -m govagent score examples/verdicts.jsonl
```

第一条展示一题的证据与答复。第二条运行 5 个案例 × 4 个实验组。第三条用虚构的独立判定演示三轮评分。离线示例由脚本选择工具，统计、制图和检查实际执行，模型 API 调用数为零。每次运行的记录位于 `output/govagent/`。评分命令只读输入并打印汇总。

| 实验组 | 工具回包附带报告要求 | 审计初稿并允许一次修订 |
|---|---|---|
| `FreeAgent_Base` | 否 | 否 |
| `GovAgent_ContractOnly` | 是 | 否 |
| `GovAgent_AuditOnly` | 否 | 是 |
| `GovAgent_Full`（默认） | 是 | 是 |

四组共用 10 个统计与绘图工具，每题最多执行 8 次工具调用。v1.2 和 v1.3 在相同配置下共享首轮请求。模型模式支持单题和批量实验，需[显式开启](docs/RUNNING.md#模型模式)，可能产生费用。

## 版本与论文范围

| 方法版本 | 用途 | 应如何解读 |
|---|---|---|
| **v1.3**（默认） | 评测后开发版 | 改进中文小样本提醒识别，独立检查一两所学校的区域均值披露风险 |
| **v1.2** | 论文 Qwen FP8 主对照实验与一线人员盲评 | 报告要求随工具观察返回，初始请求一致，加入受限的协议恢复 |
| **v1.1** | 重复云端实验与分层分析 | 保留较早的初始提示策略，不能假定四组首轮相同 |
| **EduTA** | 早期类型化任务系统 | 通过 `python run_eduta.py` 单独启动，保留历史方法作对照 |

公开版包含方法实现、合成数据生成器、测试和独立评分程序。真实学校数据库、原始试题与参考答案、盲评表、模型凭据和实验回执留在研究环境。公开适配改变了数据加载、地区与学校示例、模型传输和文件输出，具体差异见[方法说明](docs/ARCHITECTURE.md)。离线案例与自动测试只验证实现行为。论文中的模型成绩和人工评估仍对应各自的历史版本。

**发布前需人工复核。** 样本提醒不会自动隐藏数值，也无法证明某份统计可以安全公开。向模型服务发送问题前，请确认学校数据与工具返回值均允许发送。

## 开发验证

```bash
python -m pip install -r requirements-dev.txt
python scripts/doc_smoke.py
python -m pytest -q
python scripts/smoke_synthetic.py
```

前三项用于安装测试依赖、核对[源码清单](PUBLIC_SOURCE_MANIFEST.json)和运行 GovAgent 离线测试。最后一项单独检查 EduTA 的合成数据、规则查询和图表。测试中的 HTTP 模型由本机模拟服务实现。

代码按 [Apache License 2.0](LICENSE) 发布。依赖说明见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。
