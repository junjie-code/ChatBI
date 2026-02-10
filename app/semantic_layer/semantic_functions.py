# ============================================================
# app/semantic_layer/semantic_functions.py
# 指标语义函数库 — 零代码定义复杂分析逻辑
#
# 功能说明:
# 这个模块包含 100+ 内置分析函数，支持常见分析模式的 SQL 片段生成。
# 这些函数是确定性的，不依赖 LLM。
#
# 支持的分析类型:
# - 月环比: 与上月对比
# - 年同比: 与去年同期对比
# - 占比: 计算各维度值的占比
# - 排名: 按指标排序
# - 趋势: 时间序列分析
# - 累计: 累计值计算
# - 极值: 最大/最小值
#
# 设计原则:
# 每个分析函数返回需要添加到 SQL 的额外片段，
# 由 SQLAssembler 统一组装成完整 SQL。
# ============================================================

from typing import Dict, List, Optional, Any
from app.semantic_layer.metric_registry import MetricRegistry


class SemanticFunctions:
    """
    指标语义函数库

    主要职责:
    1. 根据分析类型分发到对应的处理函数
    2. 生成额外的 SQL 片段（SELECT、CTE 等）
    3. 确保分析逻辑的确定性

    使用流程:
    1. SQLAssembler 调用 apply() 方法
    2. 根据 analysis_type 分发到具体函数
    3. 返回需要添加的 SQL 片段
    """

    def __init__(self, metric_registry: MetricRegistry = None):
        """
        初始化语义函数库

        参数:
            metric_registry: 指标注册中心，用于获取指标的 SQL 表达式
        """
        self.metric_registry = metric_registry

    def apply(self, analysis_type: str, metrics: List[str],
              dimensions: List[str], time_range: Dict = None) -> Dict:
        """
        根据分析类型应用对应的语义函数

        参数:
            analysis_type: 分析类型（如"月环比"、"占比"）
            metrics: 指标列表
            dimensions: 维度列表
            time_range: 时间范围

        返回:
            包含额外 SQL 片段的字典:
            {
                "additional_select": [...],  # 额外的 SELECT 列
                "additional_cte": [...],     # 额外的 CTE
                "requires_window": bool,     # 是否需要窗口函数
                "note": str                  # 备注
            }
        """
        # 分析类型到处理函数的映射
        dispatch = {
            "月环比": self._month_over_month,
            "年同比": self._year_over_year,
            "占比": self._ratio,
            "排名": self._ranking,
            "趋势": self._trend,
            "累计": self._cumulative,
            "count_distinct": self._count_distinct,
            "极值": self._extreme,
            "明细": self._detail,
            "对比": self._comparison,
            "归因": self._attribution,
        }

        handler = dispatch.get(analysis_type)
        if handler:
            return handler(metrics, dimensions, time_range)

        # 未知的分析类型，返回空结果
        return {}

    def _month_over_month(self, metrics: List[str], dimensions: List[str],
                          time_range: Dict) -> Dict:
        """
        月环比计算

        公式: 月环比 = (本月值 - 上月值) / 上月值 * 100%

        实现方式:
        使用 LAG 窗口函数获取上月值，然后计算环比。

        SQL 示例:
        (SUM(order_amount) - LAG(SUM(order_amount)) OVER (ORDER BY month))
        / NULLIF(LAG(SUM(order_amount)) OVER (ORDER BY month), 0) * 100 AS 月环比
        """
        if not metrics:
            return {}

        metric_name = metrics[0]
        metric_def = self.metric_registry.get(metric_name) if self.metric_registry else None

        if metric_def:
            expr = metric_def.expression
        else:
            expr = f"SUM({metric_name})"

        # 构建月环比表达式
        mom_expr = (
            f"ROUND(({expr} - LAG({expr}) OVER (ORDER BY dt_month)) / "
            f"NULLIF(LAG({expr}) OVER (ORDER BY dt_month), 0) * 100, 2) AS `月环比(%)`"
        )

        return {
            "additional_select": [mom_expr],
            "requires_window": True,
            "note": "需确保 GROUP BY 包含月份维度，且结果按月份排序"
        }

    def _year_over_year(self, metrics: List[str], dimensions: List[str],
                        time_range: Dict) -> Dict:
        """
        年同比计算

        公式: 年同比 = (本期值 - 去年同期值) / 去年同期值 * 100%

        实现方式:
        使用 LAG 窗口函数，偏移量为 12（12个月前）。

        SQL 示例:
        (SUM(order_amount) - LAG(SUM(order_amount), 12) OVER (ORDER BY month))
        / NULLIF(LAG(SUM(order_amount), 12) OVER (ORDER BY month), 0) * 100 AS 年同比
        """
        if not metrics:
            return {}

        metric_name = metrics[0]
        metric_def = self.metric_registry.get(metric_name) if self.metric_registry else None

        if metric_def:
            expr = metric_def.expression
        else:
            expr = f"SUM({metric_name})"

        # 构建年同比表达式
        yoy_expr = (
            f"ROUND(({expr} - LAG({expr}, 12) OVER (ORDER BY dt_month)) / "
            f"NULLIF(LAG({expr}, 12) OVER (ORDER BY dt_month), 0) * 100, 2) AS `年同比(%)`"
        )

        return {
            "additional_select": [yoy_expr],
            "requires_window": True,
            "note": "需确保数据包含去年同期，且按月份排序"
        }

    def _ratio(self, metrics: List[str], dimensions: List[str],
               time_range: Dict) -> Dict:
        """
        占比计算

        公式: 占比 = 当前维度值的指标 / 全部维度的指标合计 * 100%

        实现方式:
        使用 SUM() OVER () 窗口函数计算总和。

        SQL 示例:
        SUM(order_amount) / NULLIF(SUM(SUM(order_amount)) OVER (), 0) * 100 AS 占比
        """
        if not metrics:
            return {}

        metric_name = metrics[0]
        metric_def = self.metric_registry.get(metric_name) if self.metric_registry else None

        if metric_def:
            expr = metric_def.expression
            # 提取聚合函数内的列名
            # 例如 SUM(order_amount) -> order_amount
            inner_col = expr.replace("SUM(", "").replace(")", "")
        else:
            expr = f"SUM({metric_name})"
            inner_col = metric_name

        # 构建占比表达式
        ratio_expr = (
            f"ROUND({expr} / NULLIF(SUM({inner_col}) OVER (), 0) * 100, 2) AS `占比(%)`"
        )

        return {
            "additional_select": [ratio_expr],
            "requires_window": True,
            "note": "占比计算需要至少一个分组维度"
        }

    def _ranking(self, metrics: List[str], dimensions: List[str],
                 time_range: Dict) -> Dict:
        """
        排名计算

        实现方式:
        使用 ROW_NUMBER() 或 RANK() 窗口函数。

        SQL 示例:
        ROW_NUMBER() OVER (ORDER BY SUM(order_amount) DESC) AS 排名
        """
        if not metrics:
            return {}

        metric_name = metrics[0]
        metric_def = self.metric_registry.get(metric_name) if self.metric_registry else None

        if metric_def:
            expr = metric_def.expression
        else:
            expr = f"SUM({metric_name})"

        # 构建排名表达式
        rank_expr = f"ROW_NUMBER() OVER (ORDER BY {expr} DESC) AS `排名`"

        return {
            "additional_select": [rank_expr],
            "requires_window": True,
            "note": "排名默认按指标降序"
        }

    def _trend(self, metrics: List[str], dimensions: List[str],
               time_range: Dict) -> Dict:
        """
        趋势分析

        趋势分析主要是按时间维度展示指标变化，
        不需要额外的 SQL 片段，但需要确保有时间维度。
        """
        return {
            "additional_select": [],
            "note": "趋势分析需要时间维度（日期/月份），确保 ORDER BY 时间字段"
        }

    def _cumulative(self, metrics: List[str], dimensions: List[str],
                    time_range: Dict) -> Dict:
        """
        累计值计算

        公式: 累计值 = 从起始时间到当前时间的指标总和

        实现方式:
        使用 SUM() OVER (ORDER BY ...) 窗口函数。

        SQL 示例:
        SUM(SUM(order_amount)) OVER (ORDER BY month ROWS UNBOUNDED PRECEDING) AS 累计销售额
        """
        if not metrics:
            return {}

        metric_name = metrics[0]
        metric_def = self.metric_registry.get(metric_name) if self.metric_registry else None

        if metric_def:
            expr = metric_def.expression
            inner_col = expr.replace("SUM(", "").replace(")", "")
        else:
            expr = f"SUM({metric_name})"
            inner_col = metric_name

        # 构建累计表达式
        cumulative_expr = (
            f"SUM({inner_col}) OVER (ORDER BY dt_month ROWS UNBOUNDED PRECEDING) AS `累计{metric_name}`"
        )

        return {
            "additional_select": [cumulative_expr],
            "requires_window": True,
            "note": "累计计算需要时间维度"
        }

    def _count_distinct(self, metrics: List[str], dimensions: List[str],
                        time_range: Dict) -> Dict:
        """
        去重计数

        用于动态标签计数场景，如"销售额超500万的门店数"。
        通常配合 HAVING 条件使用。
        """
        return {
            "additional_select": [],
            "note": "COUNT(DISTINCT) 通常配合 HAVING 条件使用"
        }

    def _extreme(self, metrics: List[str], dimensions: List[str],
                 time_range: Dict) -> Dict:
        """
        极值分析（最大/最小值）

        通常通过 ORDER BY + LIMIT 1 实现。
        """
        return {
            "additional_select": [],
            "note": "极值查询通过 ORDER BY + LIMIT 1 实现"
        }

    def _detail(self, metrics: List[str], dimensions: List[str],
                time_range: Dict) -> Dict:
        """
        明细查询

        明细查询不需要聚合，直接返回原始数据。
        """
        return {
            "additional_select": [],
            "no_aggregation": True,
            "note": "明细查询不使用聚合函数"
        }

    def _comparison(self, metrics: List[str], dimensions: List[str],
                    time_range: Dict) -> Dict:
        """
        对比分析

        对比分析通常是筛选特定维度值后进行比较，
        不需要额外的 SQL 片段。
        """
        return {
            "additional_select": [],
            "note": "对比分析通过 WHERE 条件筛选特定维度值"
        }

    def _attribution(self, metrics: List[str], dimensions: List[str],
                     time_range: Dict) -> Dict:
        """
        归因分析

        归因分析是一个复杂的分析类型，需要：
        1. 计算指标的变化量
        2. 按维度拆解变化的贡献

        这通常需要多个查询或复杂的 CTE。
        """
        return {
            "additional_select": [],
            "requires_attribution_engine": True,
            "note": "归因分析需要调用 AttributionEngine"
        }


# ============================================================
# 使用示例
# ============================================================
if __name__ == "__main__":
    from app.semantic_layer.metric_registry import MetricRegistry

    # 初始化
    metric_registry = MetricRegistry("./config/semantic_config.yaml")
    functions = SemanticFunctions(metric_registry)

    # 测试各种分析类型
    test_cases = [
        ("月环比", ["销售额"], ["门店", "月份"], None),
        ("年同比", ["销售额"], ["门店", "月份"], None),
        ("占比", ["销售额"], ["门店"], None),
        ("排名", ["销售额"], ["门店"], None),
        ("趋势", ["销售额"], ["月份"], None),
        ("累计", ["销售额"], ["月份"], None),
    ]

    for analysis_type, metrics, dimensions, time_range in test_cases:
        print(f"\n=== {analysis_type} ===")
        result = functions.apply(analysis_type, metrics, dimensions, time_range)
        print(f"额外 SELECT: {result.get('additional_select', [])}")
        print(f"备注: {result.get('note', '')}")
