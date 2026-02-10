# ============================================================
# app/agent/intent_parser.py
# LLM 意图解析器 — 提取原子化要素，不生成 SQL
#
# 核心设计思想:
# 这是 NL2MQL2SQL 架构的关键转折点。传统 NL2SQL 让 LLM 直接生成 SQL，
# 但 LLM 对物理表结构理解有限，生成的 SQL 准确率不稳定。
#
# 本模块的策略是：让 LLM 只做"理解"，不做"生成 SQL"。
# LLM 从用户问题中提取"原子化要素"，这些要素是结构化的、有限枚举的，
# LLM 的提取准确率远高于直接生成 SQL。
#
# 原子化要素包括:
# - metrics: 用户想查的指标（如销售额、订单量）
# - dimensions: 分析维度（如门店、城市）
# - filters: 筛选条件（如门店=桂林）
# - time_range: 时间范围（如2024年9月）
# - analysis_type: 分析类型（如趋势、环比、同比）
# - having: 聚合后条件（如销售额>500万）
# - order_by: 排序方式
# - limit: 数量限制
# ============================================================

import json
from typing import Dict, List, Optional, Any
from dataclasses import dataclass, field


@dataclass
class ParsedIntent:
    """
    解析后的用户意图数据结构

    这个类封装了从用户问题中提取的所有原子化要素。
    每个字段都有明确的业务含义，便于后续的 SQL 组装。
    """
    # 指标列表: 用户想查询的度量值
    # 示例: ["销售额", "订单量"]
    metrics: List[str] = field(default_factory=list)

    # 维度列表: 分析的视角/分组依据
    # 示例: ["门店", "月份"]
    dimensions: List[str] = field(default_factory=list)

    # 筛选条件: WHERE 子句的条件
    # 示例: [{"dim": "门店", "op": "=", "value": "桂林"}]
    filters: List[Dict] = field(default_factory=list)

    # 时间范围: 查询的时间区间
    # 示例: {"start": "2024-09-01", "end": "2024-09-30", "granularity": "month"}
    time_range: Optional[Dict] = None

    # 分析类型: 需要进行的分析操作
    # 示例: ["月环比", "年同比", "占比"]
    analysis_type: List[str] = field(default_factory=list)

    # HAVING 条件: 聚合后的筛选条件
    # 示例: [{"metric": "销售额", "op": ">", "value": 5000000}]
    having: List[Dict] = field(default_factory=list)

    # 排序: ORDER BY 子句
    # 示例: [{"field": "销售额", "direction": "desc"}]
    order_by: List[Dict] = field(default_factory=list)

    # 数量限制: LIMIT 子句
    # 示例: 10 (Top 10)
    limit: Optional[int] = None

    # 警告信息: 解析过程中的提示
    # 示例: ["指标'销售金额'不存在，已自动映射到'销售额'"]
    warnings: List[str] = field(default_factory=list)

    # 原始问题: 保留用户的原始输入
    original_question: str = ""


class IntentParser:
    """
    LLM 意图解析器

    主要职责:
    1. 接收用户的自然语言问题
    2. 检索相似的 Few-shot 示例
    3. 构建 prompt 并调用 LLM
    4. 从 LLM 响应中提取原子化要素
    5. 校验要素的合法性

    关键设计:
    - LLM 只负责"理解"，不生成 SQL
    - 通过 Few-shot 示例引导 LLM 输出格式
    - 通过指标/维度注册中心校验 LLM 输出
    """

    # System Prompt 模板
    # 这是引导 LLM 正确解析用户意图的关键
    SYSTEM_PROMPT = """
你是一个数据分析意图解析器。你的任务是从用户的自然语言问题中提取以下原子化要素，
以 JSON 格式输出，不要生成任何 SQL。

可用指标列表：
{available_metrics}

可用维度列表：
{available_dimensions}

输出格式（严格按此 JSON 格式输出）：
{{
    "metrics": ["指标名1", "指标名2"],
    "dimensions": ["维度名1"],
    "filters": [{{"dim": "维度名", "op": "=/>/<", "value": "值"}}],
    "time_range": {{"start": "YYYY-MM-DD", "end": "YYYY-MM-DD", "granularity": "day/week/month"}},
    "analysis_type": ["趋势/对比/排名/占比/环比/同比/极值/明细/归因"],
    "having": [{{"metric": "指标名", "op": ">/<", "value": 数值}}],
    "order_by": [{{"field": "字段名", "direction": "asc/desc"}}],
    "limit": null 或数字
}}

参考示例：
{few_shot_examples}

注意事项：
1. 只从【可用指标列表】和【可用维度列表】中选择，不要编造不存在的指标/维度
2. 如果用户问题中的词汇与列表中的某个指标/维度含义相近，映射到最接近的那个
3. "月环比"对应 analysis_type=["月环比"]，"年同比"对应 analysis_type=["年同比"]
4. 如果无法确定某个要素，设为 null，不要猜测
5. 时间表达式需要转换为具体日期范围，如"9月"转为当年9月的起止日期
6. "Top N"类问题需要设置 order_by 和 limit
7. 只输出 JSON，不要有其他文字说明
"""

    def __init__(self, llm_client, example_store, metric_registry, dimension_registry):
        """
        初始化意图解析器

        参数:
            llm_client: LLM 客户端，用于调用大语言模型
            example_store: Few-shot 示例库
            metric_registry: 指标元数据注册中心
            dimension_registry: 维度元数据注册中心
        """
        self.llm = llm_client
        self.example_store = example_store
        self.metric_registry = metric_registry
        self.dimension_registry = dimension_registry

    def parse(self, user_question: str) -> ParsedIntent:
        """
        主解析流程：从用户问题中提取原子化要素

        参数:
            user_question: 用户的自然语言问题

        返回:
            ParsedIntent 对象，包含所有提取的要素

        处理流程:
        1. 检索动态 Few-shot 示例
        2. 获取可用指标/维度列表
        3. 构建 prompt 并调用 LLM
        4. 解析 LLM 响应
        5. 校验要素合法性
        """
        # Step 1: 动态检索最相关的 Few-shot 示例
        # 这些示例会帮助 LLM 理解输出格式和解析模式
        similar_examples = self.example_store.retrieve(
            user_question=user_question,
            top_k=5  # 返回 5 个最相似的示例
        )
        few_shot_text = self.example_store.format_for_prompt(similar_examples)

        # Step 2: 获取当前可用的指标和维度列表
        # 这些列表来自语义层注册中心，是"唯一数据真相"
        available_metrics = self.metric_registry.list_metric_names_with_desc()
        available_dimensions = self.dimension_registry.list_dimension_names_with_desc()

        # Step 3: 组装 System Prompt
        system_prompt = self.SYSTEM_PROMPT.format(
            available_metrics=available_metrics,
            available_dimensions=available_dimensions,
            few_shot_examples=few_shot_text
        )

        # Step 4: 调用 LLM 进行意图解析
        user_prompt = f"请解析以下问题的查询要素：\n{user_question}"

        llm_response = self.llm.chat(
            system=system_prompt,
            user=user_prompt,
            response_format="json"  # 要求 LLM 输出 JSON 格式
        )

        # Step 5: 解析 LLM 响应
        try:
            parsed_elements = json.loads(llm_response)
        except json.JSONDecodeError as e:
            # JSON 解析失败，尝试提取 JSON 部分
            parsed_elements = self._extract_json_from_response(llm_response)
            if parsed_elements is None:
                raise ValueError(f"LLM 响应不是有效的 JSON: {e}")

        # Step 6: 校验要素合法性
        validated = self._validate_elements(parsed_elements)

        # 构建返回对象
        result = ParsedIntent(
            metrics=validated.get("metrics", []),
            dimensions=validated.get("dimensions", []),
            filters=validated.get("filters", []),
            time_range=validated.get("time_range"),
            analysis_type=validated.get("analysis_type", []),
            having=validated.get("having", []),
            order_by=validated.get("order_by", []),
            limit=validated.get("limit"),
            warnings=validated.get("_warnings", []),
            original_question=user_question
        )

        return result

    def _extract_json_from_response(self, response: str) -> Optional[Dict]:
        """
        从 LLM 响应中提取 JSON 部分

        有时 LLM 会在 JSON 前后添加一些说明文字，
        这个方法尝试提取其中的 JSON 部分。
        """
        import re

        # 尝试匹配 JSON 对象
        json_pattern = r'\{[^{}]*(?:\{[^{}]*\}[^{}]*)*\}'
        matches = re.findall(json_pattern, response, re.DOTALL)

        for match in matches:
            try:
                return json.loads(match)
            except json.JSONDecodeError:
                continue

        return None

    def _validate_elements(self, elements: Dict) -> Dict:
        """
        校验 LLM 提取的要素是否合法

        校验内容:
        - 指标名是否在注册中心
        - 维度名是否在注册中心
        - filter 中的维度是否合法
        - 时间格式是否正确

        对于不合法的要素:
        - 尝试模糊匹配找到最接近的合法值
        - 无法匹配则添加警告信息
        """
        validated = elements.copy()
        validated["_warnings"] = []

        # 校验指标
        validated_metrics = []
        for metric in elements.get("metrics", []):
            if self.metric_registry.exists(metric):
                validated_metrics.append(metric)
            else:
                # 尝试模糊匹配
                closest = self.metric_registry.fuzzy_match(metric)
                if closest:
                    validated["_warnings"].append(
                        f"指标'{metric}'不存在，已自动映射到'{closest}'"
                    )
                    validated_metrics.append(closest)
                else:
                    validated["_warnings"].append(f"指标'{metric}'无法识别，已忽略")

        validated["metrics"] = validated_metrics

        # 校验维度
        validated_dimensions = []
        for dim in elements.get("dimensions", []):
            if self.dimension_registry.exists(dim):
                validated_dimensions.append(dim)
            else:
                closest = self.dimension_registry.fuzzy_match(dim)
                if closest:
                    validated["_warnings"].append(
                        f"维度'{dim}'不存在，已自动映射到'{closest}'"
                    )
                    validated_dimensions.append(closest)
                else:
                    validated["_warnings"].append(f"维度'{dim}'无法识别，已忽略")

        validated["dimensions"] = validated_dimensions

        # 校验 filters 中的维度
        validated_filters = []
        for f in elements.get("filters", []):
            dim_name = f.get("dim")
            if self.dimension_registry.exists(dim_name):
                validated_filters.append(f)
            else:
                closest = self.dimension_registry.fuzzy_match(dim_name)
                if closest:
                    f["dim"] = closest
                    validated_filters.append(f)
                    validated["_warnings"].append(
                        f"筛选条件中的维度'{dim_name}'已映射到'{closest}'"
                    )

        validated["filters"] = validated_filters

        # 校验 having 中的指标
        validated_having = []
        for h in elements.get("having", []):
            metric_name = h.get("metric")
            if self.metric_registry.exists(metric_name):
                validated_having.append(h)
            else:
                closest = self.metric_registry.fuzzy_match(metric_name)
                if closest:
                    h["metric"] = closest
                    validated_having.append(h)

        validated["having"] = validated_having

        return validated


class MockLLMClient:
    """
    模拟 LLM 客户端，用于测试

    在没有真实 LLM API 的情况下，使用规则匹配来模拟意图解析。
    这对于开发和测试非常有用。
    """

    def chat(self, system: str, user: str, response_format: str = "text") -> str:
        """
        模拟 LLM 对话

        使用简单的规则匹配来生成响应
        """
        # 提取问题
        question = user.replace("请解析以下问题的查询要素：\n", "")

        # 简单的规则匹配
        result = {
            "metrics": [],
            "dimensions": [],
            "filters": [],
            "time_range": None,
            "analysis_type": [],
            "having": [],
            "order_by": [],
            "limit": None
        }

        # 检测指标
        if "销售额" in question:
            result["metrics"].append("销售额")
        if "订单量" in question:
            result["metrics"].append("订单量")
        if "客单价" in question:
            result["metrics"].append("客单价")

        # 检测维度
        if "门店" in question:
            result["dimensions"].append("门店")
        if "城市" in question:
            result["dimensions"].append("城市")
        if "商品类目" in question or "类目" in question:
            result["dimensions"].append("商品类目")

        # 检测筛选条件
        if "桂林" in question:
            result["filters"].append({"dim": "门店", "op": "=", "value": "桂林"})
        if "南宁" in question:
            result["filters"].append({"dim": "城市", "op": "=", "value": "南宁"})

        # 检测时间
        import re
        month_match = re.search(r'(\d+)月', question)
        if month_match:
            month = int(month_match.group(1))
            result["time_range"] = {
                "start": f"2024-{month:02d}-01",
                "end": f"2024-{month:02d}-30",
                "granularity": "month"
            }
            result["filters"].append({"dim": "月份", "op": "=", "value": str(month)})

        # 检测分析类型
        if "环比" in question:
            result["analysis_type"].append("月环比")
        if "同比" in question:
            result["analysis_type"].append("年同比")
        if "占比" in question:
            result["analysis_type"].append("占比")
        if "趋势" in question:
            result["analysis_type"].append("趋势")
        if "排名" in question or "Top" in question or "top" in question:
            result["analysis_type"].append("排名")
        if "归因" in question or "为什么" in question:
            result["analysis_type"].append("归因")

        # 检测 Top N
        top_match = re.search(r'[Tt]op\s*(\d+)', question)
        if top_match:
            result["limit"] = int(top_match.group(1))
            result["order_by"] = [{"field": result["metrics"][0] if result["metrics"] else "销售额", "direction": "desc"}]

        return json.dumps(result, ensure_ascii=False)


# ============================================================
# 使用示例
# ============================================================
if __name__ == "__main__":
    # 这是一个简单的测试示例
    from app.retrieval.example_store import ExampleStore
    from app.semantic_layer.metric_registry import MetricRegistry
    from app.semantic_layer.dimension_registry import DimensionRegistry

    # 初始化组件
    config = {"chroma_db_path": "./data/chroma_db"}
    example_store = ExampleStore(config)
    metric_registry = MetricRegistry("./config/semantic_config.yaml")
    dimension_registry = DimensionRegistry("./config/semantic_config.yaml")
    llm_client = MockLLMClient()

    # 创建解析器
    parser = IntentParser(llm_client, example_store, metric_registry, dimension_registry)

    # 测试解析
    test_questions = [
        "桂林门店9月销售额及月环比",
        "各门店销售额占比",
        "销售额Top10门店"
    ]

    for q in test_questions:
        print(f"\n问题: {q}")
        result = parser.parse(q)
        print(f"解析结果: {result}")
