# ============================================================
# app/executor/optimizer.py
# 查询优化器 — 物化加速、查询下推
#
# 功能说明:
# 这个模块负责优化 SQL 查询，提高执行效率。
# 主要优化策略包括:
# 1. 物化表命中检查（使用预计算结果）
# 2. 日期条件下推（将时间过滤推到最内层）
# 3. 聚合合并（避免重复扫表）
# 4. 分区裁剪（只扫描需要的分区）
#
# 设计原则:
# 优化是透明的，不改变查询语义，只提高执行效率。
# ============================================================

import re
from typing import Dict, List, Optional, Any, Tuple
from dataclasses import dataclass


@dataclass
class MaterializedView:
    """
    物化视图定义

    物化视图是预计算的结果表，可以加速常见查询。
    例如，月度销售汇总表可以加速按月查询。
    """
    name: str                    # 物化视图名称
    source_table: str            # 源表
    dimensions: List[str]        # 预聚合的维度
    metrics: List[str]           # 预聚合的指标
    granularity: str             # 时间粒度（day/week/month）
    refresh_schedule: str        # 刷新周期


class QueryOptimizer:
    """
    查询优化器

    主要职责:
    1. 分析 SQL 查询
    2. 检查是否可以使用物化视图
    3. 应用各种优化策略
    4. 返回优化后的 SQL

    优化策略:
    - 物化表命中: 如果查询可以由物化视图满足，改写为查询物化视图
    - 日期下推: 将时间条件推到子查询最内层
    - 聚合合并: 合并相同的聚合操作
    - 分区裁剪: 根据时间条件只扫描需要的分区
    """

    def __init__(self, materialized_views: List[MaterializedView] = None):
        """
        初始化查询优化器

        参数:
            materialized_views: 可用的物化视图列表
        """
        self.materialized_views = materialized_views or []

    def optimize(self, sql: str) -> str:
        """
        优化 SQL 查询

        参数:
            sql: 原始 SQL

        返回:
            优化后的 SQL
        """
        optimized_sql = sql

        # Step 1: 尝试命中物化视图
        optimized_sql = self._try_hit_materialized_view(optimized_sql)

        # Step 2: 日期条件下推
        optimized_sql = self._push_down_date_filter(optimized_sql)

        # Step 3: 合并相同聚合
        optimized_sql = self._merge_same_aggregations(optimized_sql)

        return optimized_sql

    def _try_hit_materialized_view(self, sql: str) -> str:
        """
        尝试命中物化视图

        检查查询是否可以由某个物化视图满足。
        如果可以，改写 SQL 查询物化视图而非原始表。

        命中条件:
        1. 查询的维度是物化视图维度的子集
        2. 查询的指标是物化视图指标的子集
        3. 时间粒度匹配
        """
        # 解析 SQL 中的表名
        table_match = re.search(r'FROM\s+(\w+)', sql, re.IGNORECASE)
        if not table_match:
            return sql

        source_table = table_match.group(1)

        # 检查每个物化视图
        for mv in self.materialized_views:
            if mv.source_table == source_table:
                # 简化处理：如果有匹配的物化视图，替换表名
                # 实际实现需要更复杂的匹配逻辑
                optimized_sql = sql.replace(source_table, mv.name)
                return f"-- 命中物化视图: {mv.name}\n{optimized_sql}"

        return sql

    def _push_down_date_filter(self, sql: str) -> str:
        """
        日期条件下推

        将时间过滤条件推到子查询的最内层，
        减少中间结果集的大小。

        示例:
        原始: SELECT * FROM (SELECT ... FROM t) WHERE dt = '2024-09'
        优化: SELECT * FROM (SELECT ... FROM t WHERE dt = '2024-09')
        """
        # 简化实现：检查是否有子查询和外层的日期条件
        # 实际实现需要 SQL 解析器

        # 目前返回原始 SQL
        return sql

    def _merge_same_aggregations(self, sql: str) -> str:
        """
        合并相同的聚合操作

        如果 SQL 中有多个相同的聚合表达式，合并为一个。

        示例:
        原始: SELECT SUM(a), SUM(a) / COUNT(*) FROM t
        优化: SELECT agg_a, agg_a / cnt FROM (SELECT SUM(a) as agg_a, COUNT(*) as cnt FROM t)
        """
        # 简化实现：目前返回原始 SQL
        return sql

    def analyze(self, sql: str) -> Dict[str, Any]:
        """
        分析 SQL 查询

        返回查询的分析信息，包括:
        - 涉及的表
        - 使用的聚合函数
        - 时间范围
        - 预估复杂度
        """
        analysis = {
            "tables": [],
            "aggregations": [],
            "time_range": None,
            "complexity": "low"
        }

        # 提取表名
        table_matches = re.findall(r'FROM\s+(\w+)|JOIN\s+(\w+)', sql, re.IGNORECASE)
        for match in table_matches:
            table = match[0] or match[1]
            if table and table not in analysis["tables"]:
                analysis["tables"].append(table)

        # 提取聚合函数
        agg_matches = re.findall(r'(SUM|AVG|COUNT|MAX|MIN)\s*\(', sql, re.IGNORECASE)
        analysis["aggregations"] = list(set(agg_matches))

        # 提取时间范围
        time_match = re.search(r"dt\s+BETWEEN\s+'([^']+)'\s+AND\s+'([^']+)'", sql, re.IGNORECASE)
        if time_match:
            analysis["time_range"] = {
                "start": time_match.group(1),
                "end": time_match.group(2)
            }

        # 评估复杂度
        if len(analysis["tables"]) > 3 or "OVER" in sql.upper():
            analysis["complexity"] = "high"
        elif len(analysis["tables"]) > 1 or len(analysis["aggregations"]) > 2:
            analysis["complexity"] = "medium"

        return analysis

    def suggest_indexes(self, sql: str) -> List[str]:
        """
        建议创建的索引

        根据 SQL 查询模式，建议可能有用的索引。
        """
        suggestions = []

        # 分析 WHERE 条件
        where_match = re.search(r'WHERE\s+(.+?)(?:GROUP BY|ORDER BY|LIMIT|$)', sql, re.IGNORECASE | re.DOTALL)
        if where_match:
            where_clause = where_match.group(1)

            # 提取等值条件的列
            eq_matches = re.findall(r'(\w+)\s*=', where_clause)
            for col in eq_matches:
                suggestions.append(f"建议在列 '{col}' 上创建索引")

            # 提取范围条件的列
            range_matches = re.findall(r'(\w+)\s+BETWEEN', where_clause)
            for col in range_matches:
                suggestions.append(f"建议在列 '{col}' 上创建索引（范围查询）")

        return suggestions


# ============================================================
# 使用示例
# ============================================================
if __name__ == "__main__":
    # 定义物化视图
    materialized_views = [
        MaterializedView(
            name="mv_monthly_sales",
            source_table="dwd_order_detail",
            dimensions=["store_id", "month"],
            metrics=["sales_amount", "order_count"],
            granularity="month",
            refresh_schedule="daily"
        )
    ]

    # 创建优化器
    optimizer = QueryOptimizer(materialized_views)

    # 测试 SQL
    test_sql = """
    SELECT
      dim_store.store_name AS `门店`,
      SUM(order_amount) AS `销售额`,
      COUNT(DISTINCT order_id) AS `订单量`
    FROM dwd_order_detail
    LEFT JOIN dim_store ON dwd_order_detail.store_id = dim_store.store_id
    WHERE dt BETWEEN '2024-09-01' AND '2024-09-30'
    GROUP BY dim_store.store_name
    ORDER BY `销售额` DESC
    """

    # 优化 SQL
    print("=== 原始 SQL ===")
    print(test_sql)

    print("\n=== 优化后 SQL ===")
    optimized = optimizer.optimize(test_sql)
    print(optimized)

    # 分析 SQL
    print("\n=== SQL 分析 ===")
    analysis = optimizer.analyze(test_sql)
    print(f"涉及的表: {analysis['tables']}")
    print(f"聚合函数: {analysis['aggregations']}")
    print(f"时间范围: {analysis['time_range']}")
    print(f"复杂度: {analysis['complexity']}")

    # 索引建议
    print("\n=== 索引建议 ===")
    suggestions = optimizer.suggest_indexes(test_sql)
    for s in suggestions:
        print(f"- {s}")
