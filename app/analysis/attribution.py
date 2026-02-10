# ============================================================
# app/analysis/attribution.py
# 归因分析引擎 — 由算法实现，非 LLM 生成，确保结果稳定
#
# 功能说明:
# 归因分析用于解释指标变化的原因。例如：
# - "8月销售额为什么涨了？" → 纵向归因
# - "A门店 vs B门店差异原因？" → 横向归因
#
# 核心设计:
# 归因逻辑由确定性算法实现，不依赖 LLM，确保结果稳定可复现。
# 这是与传统 NL2SQL 的重要区别：分析逻辑是工程化的，不是猜测的。
#
# 两种归因模式:
# 1. 纵向归因: 与过去比（时间维度的变化分析）
# 2. 横向归因: 与他人比（实体间的差异分析）
# ============================================================

from typing import Dict, List, Optional, Any, Tuple
from dataclasses import dataclass, field


@dataclass
class AttributionFactor:
    """
    归因因子

    表示某个维度值对指标变化的贡献。

    属性说明:
    - dimension: 维度名称（如"商品类目"）
    - value: 维度值（如"家电"）
    - contribution: 贡献量（绝对值）
    - percentage: 贡献占比（百分比）
    - current_value: 当前期的值
    - previous_value: 对比期的值
    """
    dimension: str
    value: str
    contribution: float
    percentage: float
    current_value: float = 0.0
    previous_value: float = 0.0


@dataclass
class AttributionResult:
    """
    归因分析结果

    属性说明:
    - total_change: 指标总变化量
    - factors: 归因因子列表（按贡献绝对值排序）
    - summary: 文字总结
    - recommendation: 建议行动
    """
    total_change: float
    factors: List[AttributionFactor] = field(default_factory=list)
    summary: str = ""
    recommendation: str = ""


class AttributionEngine:
    """
    归因分析引擎

    主要职责:
    1. 纵向归因: 分析指标随时间的变化原因
    2. 横向归因: 分析不同实体间的差异原因
    3. 生成归因报告和建议

    算法原理:
    将指标的总变化量按维度拆解，计算每个维度值的贡献。
    贡献量 = 当前期该维度值的指标 - 对比期该维度值的指标
    贡献占比 = 贡献量 / 总变化量 * 100%
    """

    def __init__(self, executor=None):
        """
        初始化归因引擎

        参数:
            executor: SQL 执行器，用于查询数据
        """
        self.executor = executor

    def vertical_attribution(self, metric: str, current_period: Dict,
                            previous_period: Dict, dimensions: List[str],
                            data: Dict = None) -> AttributionResult:
        """
        纵向归因: 分析指标随时间的变化原因

        算法步骤:
        1. 计算指标总变化量 = 本期值 - 上期值
        2. 按每个维度拆解，计算每个维度值的贡献量
        3. 排序，找出贡献最大的维度因子

        参数:
            metric: 指标名称
            current_period: 当前期数据 {"total": 总值, "by_dim": {维度: {值: 指标值}}}
            previous_period: 对比期数据（格式同上）
            dimensions: 要分析的维度列表
            data: 可选的预计算数据

        返回:
            AttributionResult 对象

        示例:
        current_period = {
            "total": 1500000,
            "by_dim": {
                "商品类目": {"家电": 800000, "服装": 500000, "食品": 200000}
            }
        }
        previous_period = {
            "total": 1350000,
            "by_dim": {
                "商品类目": {"家电": 680000, "服装": 450000, "食品": 220000}
            }
        }
        """
        # 计算总变化量
        current_total = current_period.get("total", 0)
        previous_total = previous_period.get("total", 0)
        total_change = current_total - previous_total

        if total_change == 0:
            return AttributionResult(
                total_change=0,
                factors=[],
                summary="指标无变化",
                recommendation=""
            )

        # 按维度拆解贡献
        factors = []

        for dim in dimensions:
            current_by_dim = current_period.get("by_dim", {}).get(dim, {})
            previous_by_dim = previous_period.get("by_dim", {}).get(dim, {})

            # 获取所有维度值
            all_values = set(current_by_dim.keys()) | set(previous_by_dim.keys())

            for value in all_values:
                current_val = current_by_dim.get(value, 0)
                previous_val = previous_by_dim.get(value, 0)
                contribution = current_val - previous_val

                # 计算贡献占比
                percentage = (contribution / total_change * 100) if total_change != 0 else 0

                factor = AttributionFactor(
                    dimension=dim,
                    value=value,
                    contribution=contribution,
                    percentage=round(percentage, 2),
                    current_value=current_val,
                    previous_value=previous_val
                )
                factors.append(factor)

        # 按贡献绝对值排序
        factors.sort(key=lambda x: abs(x.contribution), reverse=True)

        # 生成总结
        summary = self._generate_vertical_summary(metric, total_change, factors)
        recommendation = self._generate_recommendation(factors)

        return AttributionResult(
            total_change=total_change,
            factors=factors,
            summary=summary,
            recommendation=recommendation
        )

    def horizontal_attribution(self, metric: str, entity_a: str, entity_b: str,
                              entity_a_data: Dict, entity_b_data: Dict,
                              dimensions: List[str]) -> AttributionResult:
        """
        横向归因: 分析两个实体间的差异原因

        例如分析 "A门店 vs B门店" 的销售额差异原因。

        参数:
            metric: 指标名称
            entity_a: 实体A名称（如"桂林门店"）
            entity_b: 实体B名称（如"南宁门店"）
            entity_a_data: 实体A的数据
            entity_b_data: 实体B的数据
            dimensions: 要分析的维度列表

        返回:
            AttributionResult 对象
        """
        # 计算差距
        a_total = entity_a_data.get("total", 0)
        b_total = entity_b_data.get("total", 0)
        gap = a_total - b_total

        if gap == 0:
            return AttributionResult(
                total_change=0,
                factors=[],
                summary=f"{entity_a} 和 {entity_b} 的 {metric} 相同",
                recommendation=""
            )

        # 按维度拆解差异
        factors = []

        for dim in dimensions:
            a_by_dim = entity_a_data.get("by_dim", {}).get(dim, {})
            b_by_dim = entity_b_data.get("by_dim", {}).get(dim, {})

            all_values = set(a_by_dim.keys()) | set(b_by_dim.keys())

            for value in all_values:
                a_val = a_by_dim.get(value, 0)
                b_val = b_by_dim.get(value, 0)
                contribution = a_val - b_val

                percentage = (contribution / gap * 100) if gap != 0 else 0

                factor = AttributionFactor(
                    dimension=dim,
                    value=value,
                    contribution=contribution,
                    percentage=round(percentage, 2),
                    current_value=a_val,
                    previous_value=b_val
                )
                factors.append(factor)

        factors.sort(key=lambda x: abs(x.contribution), reverse=True)

        # 生成总结
        summary = self._generate_horizontal_summary(
            metric, entity_a, entity_b, gap, factors
        )
        recommendation = self._generate_recommendation(factors)

        return AttributionResult(
            total_change=gap,
            factors=factors,
            summary=summary,
            recommendation=recommendation
        )

    def _generate_vertical_summary(self, metric: str, total_change: float,
                                   factors: List[AttributionFactor]) -> str:
        """
        生成纵向归因的文字总结
        """
        direction = "增长" if total_change > 0 else "下降"
        abs_change = abs(total_change)

        # 格式化数值
        if abs_change >= 10000:
            change_str = f"{abs_change/10000:.2f}万"
        else:
            change_str = f"{abs_change:.2f}"

        summary = f"{metric}{direction}了{change_str}。"

        # 添加主要因子说明
        if factors:
            top_factors = factors[:3]  # 取前3个主要因子
            factor_strs = []

            for f in top_factors:
                if f.contribution > 0:
                    factor_strs.append(f"{f.dimension}'{f.value}'贡献+{f.percentage:.1f}%")
                else:
                    factor_strs.append(f"{f.dimension}'{f.value}'拖累{f.percentage:.1f}%")

            summary += "主要因素: " + "，".join(factor_strs) + "。"

        return summary

    def _generate_horizontal_summary(self, metric: str, entity_a: str,
                                     entity_b: str, gap: float,
                                     factors: List[AttributionFactor]) -> str:
        """
        生成横向归因的文字总结
        """
        if gap > 0:
            higher, lower = entity_a, entity_b
        else:
            higher, lower = entity_b, entity_a

        abs_gap = abs(gap)
        if abs_gap >= 10000:
            gap_str = f"{abs_gap/10000:.2f}万"
        else:
            gap_str = f"{abs_gap:.2f}"

        summary = f"{higher}的{metric}比{lower}高{gap_str}。"

        if factors:
            top_factors = factors[:3]
            factor_strs = []

            for f in top_factors:
                factor_strs.append(f"{f.dimension}'{f.value}'差异贡献{f.percentage:.1f}%")

            summary += "主要差异来源: " + "，".join(factor_strs) + "。"

        return summary

    def _generate_recommendation(self, factors: List[AttributionFactor]) -> str:
        """
        根据归因结果生成建议
        """
        if not factors:
            return ""

        recommendations = []

        # 找出负面贡献最大的因子
        negative_factors = [f for f in factors if f.contribution < 0]
        if negative_factors:
            worst = negative_factors[0]
            recommendations.append(
                f"建议关注{worst.dimension}'{worst.value}'的表现，"
                f"该因素拖累了{abs(worst.percentage):.1f}%"
            )

        # 找出正面贡献最大的因子
        positive_factors = [f for f in factors if f.contribution > 0]
        if positive_factors:
            best = positive_factors[0]
            recommendations.append(
                f"可借鉴{best.dimension}'{best.value}'的成功经验，"
                f"该因素贡献了{best.percentage:.1f}%"
            )

        return "；".join(recommendations)


# ============================================================
# 使用示例
# ============================================================
if __name__ == "__main__":
    # 创建归因引擎
    engine = AttributionEngine()

    # 测试纵向归因
    print("=== 纵向归因测试 ===")
    print("场景: 8月销售额为什么涨了？\n")

    current_period = {
        "total": 1500000,
        "by_dim": {
            "商品类目": {
                "家电": 800000,
                "服装": 500000,
                "食品": 200000
            }
        }
    }

    previous_period = {
        "total": 1350000,
        "by_dim": {
            "商品类目": {
                "家电": 680000,
                "服装": 450000,
                "食品": 220000
            }
        }
    }

    result = engine.vertical_attribution(
        metric="销售额",
        current_period=current_period,
        previous_period=previous_period,
        dimensions=["商品类目"]
    )

    print(f"总变化量: {result.total_change}")
    print(f"总结: {result.summary}")
    print(f"建议: {result.recommendation}")
    print("\n归因因子:")
    for f in result.factors:
        print(f"  - {f.dimension}'{f.value}': 贡献{f.contribution}, 占比{f.percentage}%")

    # 测试横向归因
    print("\n=== 横向归因测试 ===")
    print("场景: 桂林门店 vs 南宁门店差异原因？\n")

    guilin_data = {
        "total": 1200000,
        "by_dim": {
            "商品类目": {
                "家电": 600000,
                "服装": 400000,
                "食品": 200000
            }
        }
    }

    nanning_data = {
        "total": 980000,
        "by_dim": {
            "商品类目": {
                "家电": 400000,
                "服装": 380000,
                "食品": 200000
            }
        }
    }

    result2 = engine.horizontal_attribution(
        metric="销售额",
        entity_a="桂林门店",
        entity_b="南宁门店",
        entity_a_data=guilin_data,
        entity_b_data=nanning_data,
        dimensions=["商品类目"]
    )

    print(f"差距: {result2.total_change}")
    print(f"总结: {result2.summary}")
    print(f"建议: {result2.recommendation}")
