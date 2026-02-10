# NL2MQL2SQL - 智能问数 Agent

> 不让大模型"猜 SQL"，而是让大模型"理解问题"，由工程化的指标语义层确定性地组装 SQL，确保查询结果 100% 准确。

## 简介

NL2MQL2SQL 是一个创新的自然语言数据查询系统，采用 **"NL → MQL → SQL"** 的三层架构，解决了传统 NL2SQL 方案中 LLM 直接生成 SQL 导致的准确率低、结果不稳定等问题。

### 核心理念

| 传统 NL2SQL | 本项目 NL2MQL2SQL |
|------------|------------------|
| LLM 负责理解问题 + 生成 SQL | LLM **只负责理解问题**，提取原子化要素 |
| SQL 准确率 60-80%，受模型随机性影响 | SQL 准确率 **100%**，确定性组装 |
| 可解释性差 | 提供完整的指标口径、数据血缘 |
| 维护成本高 | 只需维护语义层配置，与 LLM 解耦 |

### 解决的核心问题

- **业务知识缺失**：LLM 不了解企业内部指标口径（如"销售额是否含退款"）
- **结果不确定性**：同一问题可能输出不同 SQL，与业务需要的"唯一数据真相"相悖
- **反复对数**：自然语言问数门槛低，但需反复确认数据口径

## 架构图

```
┌─────────────────────────────────────────────────────────────────────────────┐
│                              用户自然语言提问                                  │
│                    "桂林门店9月销售额及月环比、年同比"                           │
└─────────────────────────────────┬───────────────────────────────────────────┘
                                  │
                                  ▼
                    ┌─────────────────────────────┐
                    │    Dynamic Few-shot 检索     │
                    │    (ChromaDB 向量相似度)      │
                    │                             │
                    │  检索相似示例 → 注入 Prompt   │
                    └──────────────┬──────────────┘
                                   │
                                   ▼
                    ┌─────────────────────────────┐
                    │     LLM 意图解析 Agent       │
                    │                             │
                    │  提取原子化要素:              │
                    │  • 指标: 销售额              │
                    │  • 维度: 门店(桂林)          │
                    │  • 时间: 9月                │
                    │  • 分析: 月环比, 年同比       │
                    └──────────────┬──────────────┘
                                   │
                                   ▼
                    ┌─────────────────────────────┐
                    │        MQL 构建器            │
                    │                             │
                    │  • 时间表达式归一化           │
                    │  • 隐含维度补全              │
                    │  • 默认排序推断              │
                    └──────────────┬──────────────┘
                                   │
                                   ▼
┌──────────────────────────────────────────────────────────────────────────────┐
│                            指标语义层 (核心)                                   │
│  ┌────────────────┐  ┌────────────────┐  ┌────────────────┐                  │
│  │  指标注册中心    │  │  维度注册中心    │  │  逻辑数据模型   │                  │
│  │                │  │                │  │                │                  │
│  │ 销售额=SUM()   │  │ 门店→store_name│  │ 表关联关系      │                  │
│  │ 订单量=COUNT() │  │ 城市→city_name │  │ JOIN 路径      │                  │
│  └────────────────┘  └────────────────┘  └────────────────┘                  │
│                              │                                               │
│                              ▼                                               │
│                    ┌─────────────────────────────┐                           │
│                    │    确定性 SQL 组装引擎        │                           │
│                    │                             │                           │
│                    │  要素 → SQL 的工程化映射      │                           │
│                    │  metrics    → SELECT AGG()  │                           │
│                    │  dimensions → GROUP BY      │                           │
│                    │  filters    → WHERE         │                           │
│                    │  analysis   → 语义函数       │                           │
│                    └─────────────────────────────┘                           │
│                              │                                               │
│  ┌────────────────┐          │          ┌────────────────┐                   │
│  │   权限管控      │◄─────────┴─────────►│   语义函数库    │                   │
│  │                │                     │                │                   │
│  │ • 列级权限     │                     │ • 月环比       │                   │
│  │ • 行级权限     │                     │ • 年同比       │                   │
│  └────────────────┘                     │ • 占比/排名    │                   │
│                                         └────────────────┘                   │
└──────────────────────────────────────────────────────────────────────────────┘
                                   │
                                   ▼
                    ┌─────────────────────────────┐
                    │      SQL 执行引擎            │
                    │                             │
                    │   Doris / MySQL / PG        │
                    │   + 查询优化 + 物化加速       │
                    └──────────────┬──────────────┘
                                   │
                                   ▼
                    ┌─────────────────────────────┐
                    │     LLM 结果解读 Agent       │
                    │                             │
                    │  查询结果 → 自然语言回答      │
                    │  + 指标口径说明              │
                    └──────────────┬──────────────┘
                                   │
                                   ▼
┌─────────────────────────────────────────────────────────────────────────────┐
│  "桂林门店2024年9月销售额为120万元，月环比增长5.3%，年同比增长12.1%。           │
│   【数据口径】销售额为含税销售额，不含退款和消费券抵扣金额。"                    │
└─────────────────────────────────────────────────────────────────────────────┘
```

## 技术栈

| 层次 | 技术选型 | 说明 |
|------|---------|------|
| **Web 框架** | FastAPI | 高性能异步 API 框架 |
| **LLM** | DeepSeek / Qwen / OpenAI | 仅用于意图解析和结果解读 |
| **Embedding** | BAAI/bge-large-zh-v1.5 | 中文语义向量模型 |
| **向量数据库** | ChromaDB | 动态 Few-shot 示例检索 |
| **数仓引擎** | Apache Doris / MySQL / PostgreSQL | SQL 执行 |
| **配置管理** | YAML | 指标/维度/权限配置 |
| **测试框架** | pytest / unittest | 单元测试和端到端测试 |

## 项目结构

```
project/
├── config/
│   ├── settings.yaml              # 全局配置
│   └── semantic_config.yaml       # 指标语义层配置
├── app/
│   ├── main.py                    # FastAPI 入口
│   ├── retrieval/
│   │   └── example_store.py       # 动态 Few-shot 检索
│   ├── agent/
│   │   ├── intent_parser.py       # LLM 意图解析
│   │   ├── mql_builder.py         # MQL 构建器
│   │   └── answer_agent.py        # LLM 结果解读
│   ├── semantic_layer/
│   │   ├── metric_registry.py     # 指标注册中心
│   │   ├── dimension_registry.py  # 维度注册中心
│   │   ├── logical_model.py       # 逻辑数据模型
│   │   ├── sql_assembler.py       # SQL 组装引擎
│   │   ├── semantic_functions.py  # 语义函数库
│   │   └── permission.py          # 权限管控
│   ├── executor/
│   │   ├── executor.py            # SQL 执行器
│   │   └── optimizer.py           # 查询优化
│   └── analysis/
│       └── attribution.py         # 归因分析引擎
├── data/
│   ├── examples/
│   │   └── seed_examples.json     # Few-shot 种子示例
│   └── chroma_db/                 # 向量数据库存储
├── tests/
│   ├── test_intent_parser.py
│   ├── test_sql_assembler.py
│   └── test_e2e.py
├── requirements.txt
└── README.md
```

## 快速开始

### 1. 安装依赖

```bash
pip install -r requirements.txt
```

### 2. 配置

```bash
# 编辑全局配置
vim config/settings.yaml

# 编辑指标语义层配置（定义企业指标、维度、表关联）
vim config/semantic_config.yaml
```

### 3. 初始化 Few-shot 示例库

```bash
python -m app.retrieval.example_store --init --seed data/examples/seed_examples.json
```

### 4. 启动服务

```bash
# API 服务模式
uvicorn app.main:app --host 0.0.0.0 --port 8000

# 或交互式模式
python -m app.main
```

### 5. 测试查询

```bash
curl -X POST http://localhost:8000/ask \
  -H "Content-Type: application/json" \
  -d '{"question": "桂林门店9月销售额及月环比", "user_id": "manager_guilin"}'
```

## API 接口

| 端点 | 方法 | 说明 |
|------|------|------|
| `/ask` | POST | 主问答接口 |
| `/health` | GET | 健康检查 |
| `/metrics` | GET | 获取可用指标列表 |
| `/dimensions` | GET | 获取可用维度列表 |

### 请求示例

```json
{
  "question": "桂林门店9月销售额及月环比、年同比",
  "user_id": "manager_guilin",
  "debug": false
}
```

### 响应示例

```json
{
  "answer": "桂林门店2024年9月销售额为120万元，月环比增长5.3%，年同比增长12.1%。【数据口径】销售额为含税销售额，不含退款和消费券抵扣金额。",
  "data": {
    "columns": ["门店", "销售额", "月环比", "年同比"],
    "rows": [["桂林旗舰店", 1200000, 5.3, 12.1]],
    "row_count": 1
  },
  "explanation": {
    "metrics_used": [{"name": "销售额", "definition": "含税销售额，不含退款和消费券抵扣金额"}],
    "sql_used": "SELECT ..."
  }
}
```

## 支持的分析类型

| 类型 | 示例问题 | 说明 |
|------|---------|------|
| 趋势 | "近6个月销售额变化趋势" | 时间序列分析 |
| 对比 | "各门店销售额月环比/年同比" | 同环比计算 |
| 排名 | "销售额 Top 10 门店" | 排序取 TopN |
| 极值 | "销售额最高的门店" | 最大/最小值 |
| 构成 | "各门店销售额占比" | 占比分析 |
| 明细 | "桂林门店9月订单明细" | 明细查询 |
| 动态标签 | "销售额超500万的门店数" | HAVING 条件 |
| 归因 | "8月销售额为什么涨了" | 归因分析 |

## 配置说明

### 指标定义示例

```yaml
metrics:
  - name: "销售额"
    display_name: "销售额"
    description: "含税销售额，不含退款和消费券抵扣金额"
    expression: "SUM(order_amount)"
    source_table: "dwd_order_detail"
    aggregation: "SUM"
    unit: "元"
```

### 权限配置示例

```yaml
permissions:
  user_roles:
    - user_id: "manager_guilin"
      allowed_metrics: ["销售额", "订单量"]
      allowed_dimensions: ["门店", "月份"]
      row_filter: "dim_store.city_name = '桂林'"
```

## 运行测试

```bash
# 运行所有测试
python -m pytest tests/

# 运行特定测试
python -m pytest tests/test_sql_assembler.py -v
```

## License

MIT
