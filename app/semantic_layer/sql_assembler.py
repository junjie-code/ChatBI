# ============================================================
# app/semantic_layer/sql_assembler.py
# 确定性 SQL 组装引擎 — 将原子化要素工程化对齐到 SQL 结构
#
# 这是整个 NL2MQL2SQL 架构的核心引擎！
#
# 核心设计思想:
# 将 LLM 解析出的原子化要素（MQL）确定性地转换为 SQL。
# 没有任何概率/猜测成分，完全基于预定义的元数据规则。
#
# 要素 → SQL 的工程化映射关系:
# ┌──────────────────┬─────────────────────┐
# │  原子化要素        │  SQL 结构            │
# ├──────────────────┼─────────────────────┤
# │  metrics         │  SELECT ... AGG()    │
# │  dimensions      │  SELECT ... GROUP BY │
# │  filters         │  WHERE               │
# │  time_range      │  WHERE (时间条件)     │
# │  having          │  HAVING              │
# │  order_by        │  ORDER BY            │
# │  limit           │  LIMIT               │
# │  analysis_type   │  触发语义函数         │
# └──────────────────┴─────────────────────┘
# ============================================================

from typing import Dict, List, Set, Optional, Any
from dataclasses import dataclass

from app.semantic_layer.metric_registry import MetricRegistry
from app.semantic_layer.dimension_registry import DimensionRegistry
from app.semantic_layer.logical_model import LogicalModel, TableRelation
from app.semantic_layer.semantic_functions import SemanticFunctions
from app.semantic_layer.permission import PermissionChecker


@dataclass
class AssembleResult:
    """
    SQL 组装结果

    包含:
    - sql: 生成的 SQL 语句
    - explanation: 可解释性信息（指标口径、JOIN 路径等）
    """
    sql: str
    explanation: Dict


class SQLAssembler:
    """
    确定性 SQL 组装引擎

    主要职责:
    1. 接收 MQL 查询对象
    2. 权限校验
    3. 解析指标和维度，生成 SELECT 子句
    4. 处理分析类型，触发语义函数
    5. 确定 JOIN 路径
    6. 构建 WHERE、GROUP BY、HAVING、ORDER BY、LIMIT 子句
    7. 组装完整 SQL
    8. SQL 优化

    关键特性:
    - 完全确定性，无概率成分
    - 基于预定义的元数据规则
    - 提供完整的可解释性信息
    """

    def __init__(self, metric_registry: MetricRegistry,
                 dimension_registry: DimensionRegistry,
                 logical_model: LogicalModel,
                 semantic_functions: SemanticFunctions = None,
                 permission_checker: PermissionChecker = None):
        """
        初始化 SQL 组装器

        参数:
            metric_registry: 指标注册中心
            dimension_registry: 维度注册中心
            logical_model: 逻辑数据模型
            semantic_functions: 语义函数库（可选）
            permission_checker: 权限检查器（可选）
        """
        self.metrics = metric_registry
        self.dims = dimension_registry
        self.model = logical_model
        self.functions = semantic_functions or SemanticFunctions(metric_registry)
        self.permission = permission_checker

    def assemble(self, parsed_elements: Dict, user_context: Dict = None) -> AssembleResult:
        """
        主组装流程 — 确定性生成 SQL

        参数:
            parsed_elements: IntentParser/MQLBuilder 输出的原子化要素
            user_context: 用户上下文（用于权限校验）

        返回:
            AssembleResult 对象，包含 SQL 和可解释性信息

        处理步骤:
        1. 权限校验
        2. 解析指标 → SELECT 子句 + 聚合
        3. 解析维度 → SELECT + GROUP BY
        4. 处理分析类型 → 触发语义函数
        5. 确定 JOIN 路径
        6. 构建 WHERE 子句
        7. 构建 HAVING 子句
        8. 组装完整 SQL
        9. SQL 优化
        10. 构建可解释性信息
        """
        user_context = user_context or {}

        # ===== Step 1: 权限校验 =====
        if self.permission:
            self.permission.check(
                user=user_context.get("user_id", "anonymous"),
                metrics=parsed_elements.get("metrics", []),
                dimensions=[f.get("dim") for f in parsed_elements.get("filters", [])]
            )

        # ===== Step 2 & 3: 解析指标和维度 =====
        select_columns = []
        required_tables = set()
        group_by_columns = []

        # 处理维度 → SELECT + GROUP BY
        for dim_name in parsed_elements.get("dimensions", []):
            dim_def = self.dims.get(dim_name)
            if dim_def:
                # 构建列引用: table.column AS display_name
                col_ref = f"{dim_def.source_table}.{dim_def.source_column}"
                select_columns.append(f"{col_ref} AS `{dim_def.display_name}`")
                group_by_columns.append(col_ref)
                required_tables.add(dim_def.source_table)

        # 处理指标 → SELECT 聚合表达式
        metric_expressions = []
        for metric_name in parsed_elements.get("metrics", []):
            metric_def = self.metrics.get(metric_name)
            if metric_def:
                metric_expressions.append(
                    f"{metric_def.expression} AS `{metric_def.display_name}`"
                )
                required_tables.add(metric_def.source_table)

        select_columns.extend(metric_expressions)

        # ===== Step 4: 处理分析类型 → 触发语义函数 =====
        # 如 "月环比" 触发 month_over_month()，"占比" 触发 ratio()
        for analysis in parsed_elements.get("analysis_type", []):
            extra_sql = self.functions.apply(
                analysis_type=analysis,
                metrics=parsed_elements.get("metrics", []),
                dimensions=parsed_elements.get("dimensions", []),
                time_range=parsed_elements.get("time_range")
            )
            if extra_sql.get("additional_select"):
                select_columns.extend(extra_sql["additional_select"])

        # ===== Step 5: 确定 JOIN 路径 =====
        join_path = self.model.find_join_path(required_tables)

        # ===== Step 6: 构建 WHERE 子句 =====
        where_clauses = []

        # 筛选条件
        for f in parsed_elements.get("filters", []):
            dim_def = self.dims.get(f.get("dim"))
            if dim_def:
                col = f"{dim_def.source_table}.{dim_def.source_column}"
                op = f.get("op", "=")
                value = f.get("value")

                # 处理不同的操作符
                if op.lower() == "in" and isinstance(value, list):
                    values_str = ", ".join(f"'{v}'" for v in value)
                    where_clauses.append(f"{col} IN ({values_str})")
                elif op.lower() == "like":
                    where_clauses.append(f"{col} LIKE '%{value}%'")
                else:
                    where_clauses.append(f"{col} {op} '{value}'")

        # 时间范围
        time_range = parsed_elements.get("time_range")
        if time_range and time_range.get("start") and time_range.get("end"):
            # 假设时间字段是 dt 或 order_date
            where_clauses.append(
                f"dt BETWEEN '{time_range['start']}' AND '{time_range['end']}'"
            )

        # 行级权限（追加 WHERE 条件）
        if self.permission and user_context.get("user_id"):
            permission_filter = self.permission.get_row_filter(user_context["user_id"])
            if permission_filter:
                where_clauses.append(permission_filter)

        # ===== Step 7: 构建 HAVING 子句 =====
        having_clauses = []
        for h in parsed_elements.get("having", []):
            metric_def = self.metrics.get(h.get("metric"))
            if metric_def:
                having_clauses.append(
                    f"{metric_def.expression} {h.get('op', '>')} {h.get('value', 0)}"
                )

        # ===== Step 8: 组装完整 SQL =====
        sql = self._build_sql(
            select=select_columns,
            from_table=self._get_primary_table(required_tables),
            joins=join_path,
            where=where_clauses,
            group_by=group_by_columns,
            having=having_clauses,
            order_by=parsed_elements.get("order_by", []),
            limit=parsed_elements.get("limit")
        )

        # ===== Step 9: SQL 优化 =====
        optimized_sql = self._optimize(sql)

        # ===== Step 10: 构建可解释性信息 =====
        explanation = {
            "metrics_used": [
                {
                    "name": m,
                    "definition": self.metrics.get(m).description if self.metrics.get(m) else "",
                    "expression": self.metrics.get(m).expression if self.metrics.get(m) else ""
                }
                for m in parsed_elements.get("metrics", [])
            ],
            "dimensions_used": parsed_elements.get("dimensions", []),
            "filters_applied": parsed_elements.get("filters", []),
            "join_path": [str(j) for j in join_path],
            "analysis_functions": parsed_elements.get("analysis_type", []),
            "sql_used": optimized_sql
        }

        return AssembleResult(sql=optimized_sql, explanation=explanation)

    def _get_primary_table(self, required_tables: Set[str]) -> str:
        """
        确定主表（FROM 子句的表）

        优先选择事实表（dwd_/fact_ 开头），因为它通常是星型模型的中心。
        """
        for table in required_tables:
            if table.startswith("dwd_") or table.startswith("fact_"):
                return table

        # 如果没有事实表，返回第一个表
        return next(iter(required_tables)) if required_tables else "dual"

    def _build_sql(self, select: List[str], from_table: str,
                   joins: List[TableRelation], where: List[str],
                   group_by: List[str], having: List[str],
                   order_by: List[Dict], limit: Optional[int]) -> str:
        """
        纯工程化 SQL 拼接 — 无任何概率成分

        这个方法将各个 SQL 组件拼接成完整的 SQL 语句。
        每个组件都是确定性生成的，没有任何猜测。
        """
        parts = []

        # SELECT 子句
        if select:
            select_str = ",\n  ".join(select)
            parts.append(f"SELECT\n  {select_str}")
        else:
            parts.append("SELECT *")

        # FROM 子句
        parts.append(f"FROM {from_table}")

        # JOIN 子句
        for join in joins:
            parts.append(
                f"{join.join_type} JOIN {join.right_table} ON {join.join_condition}"
            )

        # WHERE 子句
        if where:
            where_str = "\n  AND ".join(where)
            parts.append(f"WHERE {where_str}")

        # GROUP BY 子句
        if group_by:
            group_by_str = ", ".join(group_by)
            parts.append(f"GROUP BY {group_by_str}")

        # HAVING 子句
        if having:
            having_str = " AND ".join(having)
            parts.append(f"HAVING {having_str}")

        # ORDER BY 子句
        if order_by:
            order_parts = []
            for o in order_by:
                field = o.get("field", "")
                direction = o.get("direction", "DESC").upper()
                order_parts.append(f"`{field}` {direction}")
            parts.append(f"ORDER BY {', '.join(order_parts)}")

        # LIMIT 子句
        if limit:
            parts.append(f"LIMIT {limit}")

        return "\n".join(parts)

    def _optimize(self, sql: str) -> str:
        """
        SQL 优化

        优化策略:
        1. 合并相同聚合（避免重复扫表）
        2. 智能日期查询下推（将时间条件推到最内层子查询）
        3. 检查是否命中物化表（预计算加速）

        注意: 这里是简化实现，实际生产环境需要更复杂的优化逻辑。
        """
        # 目前返回原始 SQL，后续可以添加优化逻辑
        return sql


# ============================================================
# 使用示例
# ============================================================
if __name__ == "__main__":
    # 初始化各组件
    config_path = "./config/semantic_config.yaml"

    metric_registry = MetricRegistry(config_path)
    dimension_registry = DimensionRegistry(config_path)
    logical_model = LogicalModel(config_path)
    semantic_functions = SemanticFunctions(metric_registry)

    # 创建 SQL 组装器
    assembler = SQLAssembler(
        metric_registry=metric_registry,
        dimension_registry=dimension_registry,
        logical_model=logical_model,
        semantic_functions=semantic_functions
    )

    # 测试用例 1: 基本查询
    print("=== 测试1: 基本查询 ===")
    parsed1 = {
        "metrics": ["销售额"],
        "dimensions": ["门店"],
        "filters": [{"dim": "城市", "op": "=", "value": "桂林"}],
        "time_range": {"start": "2024-09-01", "end": "2024-09-30"},
        "analysis_type": []
    }

    result1 = assembler.assemble(parsed1)
    print("SQL:")
    print(result1.sql)
    print()

    # 测试用例 2: 带环比的查询
    print("=== 测试2: 带环比的查询 ===")
    parsed2 = {
        "metrics": ["销售额"],
        "dimensions": ["门店", "月份"],
        "filters": [],
        "analysis_type": ["月环比"]
    }

    result2 = assembler.assemble(parsed2)
    print("SQL:")
    print(result2.sql)
    print()

    # 测试用例 3: Top N 查询
    print("=== 测试3: Top N 查询 ===")
    parsed3 = {
        "metrics": ["销售额"],
        "dimensions": ["门店"],
        "order_by": [{"field": "销售额", "direction": "desc"}],
        "limit": 10
    }

    result3 = assembler.assemble(parsed3)
    print("SQL:")
    print(result3.sql)
