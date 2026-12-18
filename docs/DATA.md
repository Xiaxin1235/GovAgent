# GovAgent 数据接口

GovAgent 默认生成一套临时合成数据。自行接入时，需要提供学校年度事实库、基础登记库、元数据映射库和行政区字典。三个 SQLite 文件按只读方式打开，清洗映射与未采集项通过临时视图生效。

## 从可运行的样例开始

```bash
python scripts/generate_synthetic_data.py --with-overlay --output data/synthetic
```

生成器只向空目录写入，包含 6 所虚构学校、2020 至 2023 年共 24 条学校年度记录和 83 个题项。请查看 `data/synthetic/research_dataset.json` 以及同目录下的登记字典。离线演示会自己创建这套数据。仅在需要检查文件、运行历史对照或接入自有数据时才需要单独生成。

[模型模式](RUNNING.md#模型模式)可通过 `--dataset data/synthetic/research_dataset.json` 显式选定该配置。数据加载只读，模型模式仍可能向指定服务发送问题和查询结果。请勿将真实配置、数据库或可识别学校的记录提交到 Git。

## 基础 SQLite 接口

```sql
CREATE TABLE questions (
    id INTEGER PRIMARY KEY,
    content TEXT,
    level3_weight REAL,
    level1_name TEXT,
    level1_description TEXT,
    level1_weight REAL,
    level2_name TEXT,
    level2_description TEXT,
    level2_weight REAL
);
CREATE TABLE schools (
    id INTEGER PRIMARY KEY,
    province TEXT, city TEXT, district TEXT, school_name TEXT,
    year TEXT, school_type TEXT, school_area_type TEXT,
    class_num TEXT, teacher_num TEXT, student_num TEXT,
    data_mark INTEGER, region TEXT
);
CREATE TABLE answers (
    school_id INTEGER,
    question_id INTEGER,
    value REAL,
    normalized_value REAL
);
CREATE INDEX answers_school_id ON answers(school_id);
CREATE INDEX answers_question_id ON answers(question_id);
```

`schools.id` 表示学校年度观测，不能直接当成跨年的学校身份编码。`answers.school_id` 与之关联。`value` 为题项原始数值，`normalized_value` 为归一化值。缺失值使用 SQL NULL，有效的零值保留。题号和指标语义必须与 `evaluation_templates/` 中的定义一致。不同聚合口径不能相互替代。

## 三库配置

可参考[配置示例](../config/research_dataset.example.json)和[字典示例](../config/geography_registry.example.json)。每个数据文件需填写实际路径和 SHA-256。GovAgent 的 `--dataset` 将所有相对路径按配置所在目录解析。若复制了生成器的输出，请先更新其中的绝对路径。

| 配置键 | 内容 |
|---|---|
| `source` | 含完整事实的基础快照 |
| `base_v1` | `school_records`：与 schools 对应的字段，以及 `normalized_province`、`normalized_city`、`normalized_district` |
| `mapping_v5` | 元数据映射、格式扩展及待核状态 |
| `registry` | 行政区登记配置，包含省级范围、别名、父子关系、同名候选与适用年份 |
| `uncollected_items`（可选） | 按年度登记未采集的题号列表，适用于当前数据 |

映射数据库包含以下三张表。未应用的映射可以使用空表。

```sql
CREATE TABLE record_metadata (
    source_school_year_id INTEGER, year TEXT,
    normalized_province TEXT, normalized_city TEXT, normalized_district TEXT,
    PRIMARY KEY (source_school_year_id, year)
);
CREATE TABLE format_extension_v5 (
    source_school_year_id INTEGER, year TEXT, new_value TEXT, rule_id TEXT,
    PRIMARY KEY (source_school_year_id, year)
);
CREATE TABLE research_review_v5 (
    source_school_year_id INTEGER, year TEXT, status TEXT,
    PRIMARY KEY (source_school_year_id, year)
);
```

映射按年度 ID 与年度关联。统一视图同时保留规范值与原始值。行政区登记配置须覆盖所用年份，歧义需要额外范围信息。

## 采集范围

若配置了 `uncollected_items`，对应文件应为 UTF-8 JSON。下例仅用于说明字段格式。

```json
{"version":"fictional-mask-v1","items_by_year":{"2023":[8]}}
```

清单中的年份须属于登记字典适用年份，题号是 1 至 83 的不重复整数。这个示例会从可查询视图排除 2023 年第 8 题。2022 年该题仍可查询，其他已采集题项中的真实零值仍保留。系统不从样本中的零值反推采集状态。未配置时不预设排除项。

## 历史 EduTA 模块

教师模块读取 `data/demo/` 内的 CSV，字段接口定义位于 `contracts/data_contract_v0.1.json`。`python scripts/mock_transform.py` 只生成虚构记录，方便体验教师查询与评估。实际数据可以按同一字段接口自行准备。
