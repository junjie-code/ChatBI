# ============================================================
# app/agent/mql_builder.py
# MQL 构建器 — 将 IntentParser 的输出标准化为 MQL 对象
#
# MQL (Metric Query Language) 是一种结构化的查询语言，
# 作为 IntentParser 和 SQLAssembler 之间的桥梁。
#
# 主要职责:
# 1. 时间表达式归一化（"9月" → 具体日期范围）
# 2. 隐含维度补全（"月环比"隐含需要"月份"维度）
# 3. 默认排序推断（"Top 10" 隐含 order_by desc + limit 10）
# 4. 数据校验和规范化
# ============================================================

import json
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Any
from dataclasses import dataclass, field, asdict
import calendar


@dataclass
class MQLQuery:
    """
    结构化的 MQL（Metric Query Language）查询对象

    MQL 是一种抽象的查询表示，独立于具体的 SQL 方言。
    它描述了"查什么"而不是"怎么查"，让 SQL 组装器可以
    根据不同的数据库生成对应的 SQL。

    属性说明:
    - metrics: 要查询的指标列表
    - dimensions: 分组维度列表
    - filters: WHERE 条件
    - time_range: 时间范围（已归一化为具体日期）
    - analysis_type: 分析类型（触发语义函数）
    - having: HAVING 条件
    - order_by: 排序规则
    - limit: 结果数量限制
    """
    metrics: List[str] = field(default_factory=list)
    dimensions: List[str] = field(default_factory=list)
    filters: List[Dict] = field(default_factory=list)
    time_range: Optional[Dict] = None
    analysis_type: List[str] = field(default_factory=list)
    having: List[Dict] = field(default_factory=list)
    order_by: List[Dict] = field(default_factory=list)
    limit: Optional[int] = None

    def to_dict(self) -> Dict:
        """转换为字典格式"""
        return asdict(self)

    def to_json(self) -> str:
        """转换为 JSON 字符串"""
        return json.dumps(self.to_dict(), ensure_ascii=False, indent=2)


class MQLBuilder:
    """
    MQL 构建器

    将 IntentParser 的原始输出规范化为 MQLQuery 对象。
    主要处理:
    1. 时间表达式归一化
    2. 隐含维度补全
    3. 默认排序推断
    4. 数据校验
    """

    # 分析类型与隐含维度的映射关系
    # 某些分析类型需要特定的维度才能计算
    ANALYSIS_IMPLICIT_DIMENSIONS = {
        "月环比": ["月份"],      # 月环比需要月份维度
        "年同比": ["月份"],      # 年同比需要月份维度
        "趋势": ["月份"],        # 趋势分析需要时间维度
        "日趋势": ["日期"],      # 日趋势需要日期维度
        "周趋势": ["周"],        # 周趋势需要周维度
    }

    def __init__(self, current_year: int = None):
        """
        初始化 MQL 构建器

        参数:
            current_year: 当前年份，用于时间归一化。默认使用系统当前年份。
        """
        self.current_year = current_year or datetime.now().year

    def build(self, parsed_elements: Dict) -> MQLQuery:
        """
        主构建流程：将解析结果转换为 MQLQuery

        参数:
            parsed_elements: IntentParser 输出的原子化要素字典

        返回:
            MQLQuery 对象

        处理步骤:
        1. 复制基本字段
        2. 时间归一化
        3. 隐含维度补全
        4. 排序推断
        """
        mql = MQLQuery()

        # Step 1: 复制基本字段
        mql.metrics = parsed_elements.get("metrics", [])
        mql.dimensions = parsed_elements.get("dimensions", [])
        mql.filters = parsed_elements.get("filters", [])
        mql.having = parsed_elements.get("having", [])
        mql.order_by = parsed_elements.get("order_by", [])
        mql.limit = parsed_elements.get("limit")
        mql.analysis_type = parsed_elements.get("analysis_type", [])

        # Step 2: 时间归一化
        # 将模糊的时间表达（如"9月"、"近30天"）转为精确的日期范围
        raw_time_range = parsed_elements.get("time_range")
        mql.time_range = self._normalize_time(raw_time_range)

        # Step 3: 隐含维度补全
        # 根据分析类型自动添加必需的维度
        mql = self._infer_implicit_dimensions(mql)

        # Step 4: 排序推断
        # 如果有 limit 但没有 order_by，自动添加默认排序
        mql = self._infer_order_by(mql)

        return mql

    def _normalize_time(self, time_range: Optional[Dict]) -> Optional[Dict]:
        """
        将模糊时间表达转为精确日期范围

        支持的时间表达格式:
        - 月份: {"month": 9} → 2024-09-01 ~ 2024-09-30
        - 季度: {"quarter": 3} → 2024-07-01 ~ 2024-09-30
        - 相对时间: {"type": "recent", "value": 30, "unit": "day"} → 近30天
        - 具体日期: {"start": "2024-09-01", "end": "2024-09-30"}

        参数:
            time_range: 原始时间范围字典

        返回:
            归一化后的时间范围字典，包含 start, end, granularity
        """
        if not time_range:
            return None

        # 如果已经是标准格式，直接返回
        if "start" in time_range and "end" in time_range:
            return {
                "start": time_range["start"],
                "end": time_range["end"],
                "granularity": time_range.get("granularity", "day")
            }

        # 处理月份格式
        if "month" in time_range:
            month = int(time_range["month"])
            year = time_range.get("year", self.current_year)
            return self._get_month_range(year, month)

        # 处理季度格式
        if "quarter" in time_range:
            quarter = int(time_range["quarter"])
            year = time_range.get("year", self.current_year)
            return self._get_quarter_range(year, quarter)

        # 处理相对时间格式（如"近30天"）
        if time_range.get("type") == "recent":
            value = time_range.get("value", 30)
            unit = time_range.get("unit", "day")
            return self._get_recent_range(value, unit)

        # 处理年份格式
        if "year" in time_range and len(time_range) == 1:
            year = int(time_range["year"])
            return {
                "start": f"{year}-01-01",
                "end": f"{year}-12-31",
                "granularity": "year"
            }

        return time_range

    def _get_month_range(self, year: int, month: int) -> Dict:
        """
        获取指定月份的日期范围

        参数:
            year: 年份
            month: 月份 (1-12)

        返回:
            {"start": "YYYY-MM-01", "end": "YYYY-MM-DD", "granularity": "month"}
        """
        # 获取该月的最后一天
        _, last_day = calendar.monthrange(year, month)

        return {
            "start": f"{year}-{month:02d}-01",
            "end": f"{year}-{month:02d}-{last_day:02d}",
            "granularity": "month"
        }

    def _get_quarter_range(self, year: int, quarter: int) -> Dict:
        """
        获取指定季度的日期范围

        参数:
            year: 年份
            quarter: 季度 (1-4)

        返回:
            {"start": "YYYY-MM-01", "end": "YYYY-MM-DD", "granularity": "quarter"}
        """
        # 季度对应的起始月份
        quarter_start_months = {1: 1, 2: 4, 3: 7, 4: 10}
        quarter_end_months = {1: 3, 2: 6, 3: 9, 4: 12}

        start_month = quarter_start_months[quarter]
        end_month = quarter_end_months[quarter]
        _, last_day = calendar.monthrange(year, end_month)

        return {
            "start": f"{year}-{start_month:02d}-01",
            "end": f"{year}-{end_month:02d}-{last_day:02d}",
            "granularity": "quarter"
        }

    def _get_recent_range(self, value: int, unit: str) -> Dict:
        """
        获取相对时间范围（如"近30天"）

        参数:
            value: 数值
            unit: 单位 (day/week/month)

        返回:
            {"start": "YYYY-MM-DD", "end": "YYYY-MM-DD", "granularity": "day"}
        """
        today = datetime.now()

        if unit == "day":
            start_date = today - timedelta(days=value)
            granularity = "day"
        elif unit == "week":
            start_date = today - timedelta(weeks=value)
            granularity = "week"
        elif unit == "month":
            # 简化处理：每月按30天计算
            start_date = today - timedelta(days=value * 30)
            granularity = "month"
        else:
            start_date = today - timedelta(days=value)
            granularity = "day"

        return {
            "start": start_date.strftime("%Y-%m-%d"),
            "end": today.strftime("%Y-%m-%d"),
            "granularity": granularity
        }

    def _infer_implicit_dimensions(self, mql: MQLQuery) -> MQLQuery:
        """
        根据分析类型补全隐含需要的维度

        某些分析类型需要特定的维度才能计算:
        - "月环比" / "年同比" → 需要时间维度（月份）
        - "占比" → 需要至少一个分组维度
        - "趋势" → 需要时间维度

        参数:
            mql: MQLQuery 对象

        返回:
            补全维度后的 MQLQuery 对象
        """
        for analysis in mql.analysis_type:
            # 查找该分析类型需要的隐含维度
            implicit_dims = self.ANALYSIS_IMPLICIT_DIMENSIONS.get(analysis, [])

            for dim in implicit_dims:
                if dim not in mql.dimensions:
                    mql.dimensions.append(dim)

        # 特殊处理：占比分析需要至少一个维度
        if "占比" in mql.analysis_type and not mql.dimensions:
            # 如果没有维度，添加警告（实际应用中可能需要报错）
            pass

        return mql

    def _infer_order_by(self, mql: MQLQuery) -> MQLQuery:
        """
        推断默认排序规则

        如果设置了 limit 但没有 order_by，自动添加默认排序:
        - 按第一个指标降序排列

        这对于 "Top N" 类查询很重要。

        参数:
            mql: MQLQuery 对象

        返回:
            添加排序后的 MQLQuery 对象
        """
        # 如果有 limit 但没有 order_by
        if mql.limit and not mql.order_by:
            # 默认按第一个指标降序
            if mql.metrics:
                mql.order_by = [{
                    "field": mql.metrics[0],
                    "direction": "desc"
                }]

        # 如果有排名分析类型但没有排序
        if "排名" in mql.analysis_type and not mql.order_by:
            if mql.metrics:
                mql.order_by = [{
                    "field": mql.metrics[0],
                    "direction": "desc"
                }]

        return mql

    def validate(self, mql: MQLQuery) -> List[str]:
        """
        验证 MQL 查询的完整性和合法性

        返回:
            错误信息列表，空列表表示验证通过
        """
        errors = []

        # 检查是否有指标
        if not mql.metrics and "明细" not in mql.analysis_type:
            errors.append("查询必须包含至少一个指标（明细查询除外）")

        # 检查 having 条件中的指标是否在 metrics 中
        for h in mql.having:
            if h.get("metric") not in mql.metrics:
                errors.append(f"HAVING 条件中的指标 '{h.get('metric')}' 不在查询指标列表中")

        # 检查 order_by 中的字段是否有效
        valid_fields = set(mql.metrics + mql.dimensions)
        for o in mql.order_by:
            if o.get("field") not in valid_fields:
                errors.append(f"排序字段 '{o.get('field')}' 不在查询字段中")

        return errors


# ============================================================
# 使用示例
# ============================================================
if __name__ == "__main__":
    # 创建构建器
    builder = MQLBuilder(current_year=2024)

    # 测试用例 1: 基本查询
    parsed1 = {
        "metrics": ["销售额"],
        "dimensions": ["门店"],
        "filters": [{"dim": "门店", "op": "=", "value": "桂林"}],
        "time_range": {"month": 9},
        "analysis_type": ["月环比"]
    }

    mql1 = builder.build(parsed1)
    print("测试1 - 基本查询:")
    print(mql1.to_json())
    print()

    # 测试用例 2: Top N 查询
    parsed2 = {
        "metrics": ["销售额"],
        "dimensions": ["门店"],
        "limit": 10,
        "analysis_type": ["排名"]
    }

    mql2 = builder.build(parsed2)
    print("测试2 - Top N 查询:")
    print(mql2.to_json())
    print()

    # 测试用例 3: 近30天查询
    parsed3 = {
        "metrics": ["订单量"],
        "dimensions": ["日期"],
        "time_range": {"type": "recent", "value": 30, "unit": "day"},
        "analysis_type": ["趋势"]
    }

    mql3 = builder.build(parsed3)
    print("测试3 - 近30天查询:")
    print(mql3.to_json())
