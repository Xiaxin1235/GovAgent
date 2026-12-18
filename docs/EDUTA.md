# EduTA 历史对照

EduTA 是较早的学校与地区数字化分析系统。它先把问题解析成类型化任务，再由程序校正、校验并调用注册计算器，最后组织答案。GovAgent 让模型自行选择工具，并根据实际结果核对报告。两个入口可以独立运行。

## 离线检查

在已安装[首页依赖](../README.md)的仓库根目录执行以下命令。

```powershell
python scripts/smoke_synthetic.py
```

脚本在 `data/` 下新建虚构数据，按规则模式检查地区均分、单校得分、题项原值、地区比较和雷达图。结果位于 `output/smoke_synthetic/`。不需要模型凭据。

## 运行原工作台

以下示例假定 `data/eduta_demo` 为空。若已有生成好的样例，可跳过生成步骤并指定其配置。

```powershell
python scripts/generate_synthetic_data.py --with-overlay --output data/eduta_demo
$env:TEACHER_EVAL_RESEARCH_CONFIG = (Resolve-Path "data/eduta_demo/research_dataset.json").Path
$env:TEACHER_EVAL_QUERY_MODE = "rule"
python run_eduta.py serve --port 8601 --no-browser
```

打开 [EduTA 本机页面](http://127.0.0.1:8601)，按终端实际端口访问。网页默认选择“规则词面识别（对照）”。可直接点选合成数据示例并提问。也可用 `python run_eduta.py` 自动打开默认页面。请在独立终端中运行，避免沿用其他业务库、状态库或模型配置。

| 历史配置 | 行为 |
|---|---|
| G0 | 规则解析、确定性计算、规则正文 |
| G1 | 模型解析、程序校正、确定性计算和模型解释 |
| G2 | 在模型路径中增加契约、执行和正文核验，必要时修订 |
| G2NR / G2W | 分别关闭修订或保留正文并添加提醒 |

EduTA 的模型配置沿用本机加密凭据和 `TEACHER_EVAL_*` 环境变量。完整凭据界面依赖 Windows DPAPI。启用相应模型功能可能产生费用。历史模型路径与 GovAgent 的 `GOVAGENT_*` 配置相互独立。
