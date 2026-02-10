# ============================================================
# app/semantic_layer/metric_registry.py
# 指标元数据注册中心 — "同一指标对应唯一口径"
#
# 核心设计思想:
# 这是确保 SQL 100% 准确的基石。每个指标的计算逻辑被精确定义，
# 不依赖 LLM 猜测。当用户查询"销售额"时，系统知道它的精确含义：
# - 计算公式: SUM(order_amount)
# - 业务口径: 含税销售额，不含退款和消费券抵扣
# - 数据来源: dwd_order_detail 表
#
# 这种设计解决了传统 NL2SQL 的核心问题：
# LLM 不知道企业内部的指标口径，只能"猜"SQL，导致结果不准确。
# ============================================================

import yaml
from typing import Dict, List, Optional, Any
from dataclasses import dataclass, field
from difflib import SequenceMatcher


@dataclass
class MetricDefinition:
    """
    单个指标的完整元数据定义

    这个类封装了一个指标的所有信息，是"唯一数据真相"的载体。
    每个字段都有明确的用途，共同确保 SQL 生成的确定性。

    属性说明:
    - name: 指标名称，用于匹配用户查询（如"销售额"）
    - display_name: 展示名称，用于结果展示
    - description: 业务含义，这是最重要的字段，定义了指标的业务口径
    - expression: SQL 聚合表达式，如 "SUM(order_amount)"
    - source_table: 数据来源表
    - source_column: 数据来源列
    - aggregation: 聚合方式（SUM/AVG/COUNT/COUNT_DISTINCT/MAX/MIN/DERIVED）
    - available_dimensions: 可分析维度列表，限制该指标可以按哪些维度分析
    - data_type: 数据类型
    - unit: 单位（元、笔、人等）
    - owner: 指标负责人
    - lineage: 数据血缘信息
    """
    name: str
    display_name: str = ""
    description: str = ""
    expression: str = ""
    source_table: str = ""
    source_column: str = ""
    aggregation: str = "SUM"
    available_dimensions: List[str] = field(default_factory=list)
    data_type: str = "DECIMAL(18,2)"
    unit: str = ""
    owner: str = ""
    lineage: Dict = field(default_factory=dict)

    def __post_init__(self):
        """初始化后处理"""
        if not self.display_name:
            self.display_name = self.name


class MetricRegistry:
    """
    指标注册中心

    主要职责:
    1. 从配置文件加载指标定义
    2. 提供指标查询接口（精确匹配、模糊匹配）
    3. 生成指标列表供 LLM prompt 使用
    4. 校验指标是否存在

    使用流程:
    1. 初始化时从 YAML 配置加载所有指标
    2. IntentParser 调用 exists() 校验 LLM 提取的指标
    3. SQLAssembler 调用 get() 获取指标的 SQL 表达式
    """

    def __init__(self, config_path: str):
        """
        初始化指标注册中心

        参数:
            config_path: 语义层配置文件路径（semantic_config.yaml）
        """
        self.metrics: Dict[str, MetricDefinition] = {}
        self._load_from_config(config_path)

    def _load_from_config(self, config_path: str):
        """
        从 YAML 配置文件加载所有指标定义

        配置文件格式示例:
        metrics:
          - name: "销售额"
            description: "含税销售额，不含退款"
            expression: "SUM(order_amount)"
            ...
        """
        try:
            with open(config_path, 'r', encoding='utf-8') as f:
                config = yaml.safe_load(f)
        except FileNotFoundError:
            print(f"警告: 配置文件不存在 {config_path}，使用空配置")
            config = {"metrics": []}
        except yaml.YAMLError as e:
            print(f"警告: YAML 解析错误 {e}，使用空配置")
            config = {"metrics": []}

        # 解析每个指标定义
        for metric_cfg in config.get("metrics", []):
            metric = MetricDefinition(
                name=metric_cfg.get("name", ""),
                display_name=metric_cfg.get("display_name", ""),
                description=metric_cfg.get("description", ""),
                expression=metric_cfg.get("expression", ""),
                source_table=metric_cfg.get("source_table", ""),
                source_column=metric_cfg.get("source_column", ""),
                aggregation=metric_cfg.get("aggregation", "SUM"),
                available_dimensions=metric_cfg.get("available_dimensions", []),
                data_type=metric_cfg.get("data_type", "DECIMAL(18,2)"),
                unit=metric_cfg.get("unit", ""),
                owner=metric_cfg.get("owner", ""),
                lineage=metric_cfg.get("lineage", {})
            )
            self.metrics[metric.name] = metric

    def get(self, metric_name: str) -> Optional[MetricDefinition]:
        """
        精确获取指标定义

        参数:
            metric_name: 指标名称

        返回:
            MetricDefinition 对象，不存在则返回 None
        """
        return self.metrics.get(metric_name)

    def exists(self, metric_name: str) -> bool:
        """
        检查指标是否存在

        参数:
            metric_name: 指标名称

        返回:
            True 如果指标存在，否则 False
        """
        return metric_name in self.metrics

    def fuzzy_match(self, query: str, threshold: float = 0.6) -> Optional[str]:
        """
        模糊匹配指标名称

        当 LLM 提取的指标名与注册名不完全一致时，
        通过字符串相似度找到最接近的指标。

        示例:
        - "销售金额" → "销售额"
        - "订单数" → "订单量"

        参数:
            query: 查询的指标名
            threshold: 相似度阈值，低于此值不返回结果

        返回:
            最匹配的指标名，或 None
        """
        best_match = None
        best_score = 0

        for name in self.metrics:
            # 使用 SequenceMatcher 计算字符串相似度
            # 这是 Python 标准库提供的序列匹配算法
            score = SequenceMatcher(None, query, name).ratio()

            if score > best_score and score >= threshold:
                best_match = name
                best_score = score

        return best_match

    def list_metric_names(self) -> List[str]:
        """
        获取所有指标名称列表

        返回:
            指标名称列表
        """
        return list(self.metrics.keys())

    def list_metric_names_with_desc(self) -> str:
        """
        格式化输出所有指标名+描述

        这个方法生成的文本会注入到 LLM prompt 中，
        让 LLM 知道有哪些可用的指标。

        返回格式:
        - 销售额: 含税销售额，不含退款（聚合方式: SUM）
        - 订单量: 有效订单数量（聚合方式: COUNT_DISTINCT）
        """
        lines = []
        for name, metric in self.metrics.items():
            line = f"- {name}: {metric.description}"
            if metric.aggregation:
                line += f"（聚合方式: {metric.aggregation}）"
            lines.append(line)

        return "\n".join(lines)

    def get_metrics_for_dimension(self, dimension: str) -> List[str]:
        """
        获取支持指定维度的所有指标

        参数:
            dimension: 维度名称

        返回:
            支持该维度的指标名称列表
        """
        result = []
        for name, metric in self.metrics.items():
            if dimension in metric.available_dimensions:
                result.append(name)
        return result

    def validate_metric_dimension(self, metric_name: str, dimension: str) -> bool:
        """
        校验指标是否支持指定维度

        参数:
            metric_name: 指标名称
            dimension: 维度名称

        返回:
            True 如果指标支持该维度
        """
        metric = self.get(metric_name)
        if not metric:
            return False

        # 如果 available_dimensions 为空，表示支持所有维度
        if not metric.available_dimensions:
            return True

        return dimension in metric.available_dimensions


# ============================================================
# 使用示例
# ============================================================
if __name__ == "__main__":
    # 初始化注册中心
    registry = MetricRegistry("./config/semantic_config.yaml")

    # 测试精确查询
    print("=== 精确查询测试 ===")
    metric = registry.get("销售额")
    if metric:
        print(f"指标名: {metric.name}")
        print(f"描述: {metric.description}")
        print(f"表达式: {metric.expression}")
        print(f"来源表: {metric.source_table}")

    # 测试模糊匹配
    print("\n=== 模糊匹配测试 ===")
    test_queries = ["销售金额", "订单数", "客户单价"]
    for q in test_queries:
        match = registry.fuzzy_match(q)
        print(f"'{q}' → '{match}'")

    # 测试指标列表
    print("\n=== 指标列表 ===")
    print(registry.list_metric_names_with_desc())
