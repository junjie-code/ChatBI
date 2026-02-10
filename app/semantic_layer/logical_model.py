# ============================================================
# app/semantic_layer/logical_model.py
# 逻辑数据模型 — 预定义表间关联关系
#
# 功能说明:
# 逻辑数据模型管理数仓表间的关联关系。业务人员无需关心数据来源于
# 哪张表，系统根据指标/维度自动确定需要的表和 JOIN 路径。
#
# 核心能力:
# 1. 存储表结构信息（列、主键等）
# 2. 存储表间关联关系（JOIN 条件）
# 3. 自动计算最短 JOIN 路径
#
# 这解决了一个关键问题：
# 当查询涉及多张表时，如何自动确定 JOIN 顺序和条件？
# 传统 NL2SQL 让 LLM 猜测 JOIN，容易出错。
# 本模块通过预定义的关联关系，确定性地生成 JOIN 语句。
# ============================================================

import yaml
from typing import Dict, List, Set, Optional, Tuple
from dataclasses import dataclass, field
from collections import defaultdict, deque


@dataclass
class TableRelation:
    """
    表间关联关系定义

    描述两张表之间的 JOIN 关系，包括:
    - 左表和右表
    - JOIN 类型（INNER/LEFT/RIGHT）
    - JOIN 条件

    示例:
    TableRelation(
        left_table="dwd_order_detail",
        right_table="dim_store",
        join_type="LEFT",
        join_condition="dwd_order_detail.store_id = dim_store.store_id"
    )
    """
    left_table: str
    right_table: str
    join_type: str = "LEFT"  # INNER / LEFT / RIGHT
    join_condition: str = ""
    description: str = ""

    def __str__(self):
        return f"{self.left_table} {self.join_type} JOIN {self.right_table} ON {self.join_condition}"


@dataclass
class TableInfo:
    """
    表信息定义

    存储单张表的元数据:
    - 表名
    - 主键
    - 列列表
    - 描述
    """
    name: str
    primary_key: str = ""
    columns: List[str] = field(default_factory=list)
    description: str = ""


class LogicalModel:
    """
    逻辑数据模型

    主要职责:
    1. 加载和存储表结构信息
    2. 加载和存储表间关联关系
    3. 构建关联图（用于路径搜索）
    4. 计算最短 JOIN 路径

    使用流程:
    1. 初始化时从配置加载表和关联关系
    2. SQLAssembler 调用 find_join_path() 获取 JOIN 路径
    3. 根据 JOIN 路径生成 SQL 的 FROM 和 JOIN 子句
    """

    def __init__(self, config_path: str):
        """
        初始化逻辑数据模型

        参数:
            config_path: 语义层配置文件路径
        """
        self.tables: Dict[str, TableInfo] = {}      # 表名 -> 表信息
        self.relations: List[TableRelation] = []    # 关联关系列表
        self.join_graph: Dict[str, List[Tuple[str, TableRelation]]] = defaultdict(list)  # 邻接表

        self._load_from_config(config_path)
        self._build_join_graph()

    def _load_from_config(self, config_path: str):
        """
        从配置文件加载表和关联关系

        配置文件格式:
        logical_model:
          tables:
            - name: "dwd_order_detail"
              primary_key: "order_id"
              columns: [order_id, order_date, ...]
          relations:
            - left_table: "dwd_order_detail"
              right_table: "dim_store"
              join_type: "LEFT"
              join_condition: "..."
        """
        try:
            with open(config_path, 'r', encoding='utf-8') as f:
                config = yaml.safe_load(f)
        except FileNotFoundError:
            print(f"警告: 配置文件不存在 {config_path}")
            config = {}
        except yaml.YAMLError as e:
            print(f"警告: YAML 解析错误 {e}")
            config = {}

        logical_model = config.get("logical_model", {})

        # 加载表信息
        for table_cfg in logical_model.get("tables", []):
            table = TableInfo(
                name=table_cfg.get("name", ""),
                primary_key=table_cfg.get("primary_key", ""),
                columns=table_cfg.get("columns", []),
                description=table_cfg.get("description", "")
            )
            self.tables[table.name] = table

        # 加载关联关系
        for rel_cfg in logical_model.get("relations", []):
            relation = TableRelation(
                left_table=rel_cfg.get("left_table", ""),
                right_table=rel_cfg.get("right_table", ""),
                join_type=rel_cfg.get("join_type", "LEFT"),
                join_condition=rel_cfg.get("join_condition", ""),
                description=rel_cfg.get("description", "")
            )
            self.relations.append(relation)

    def _build_join_graph(self):
        """
        构建关联图（邻接表表示）

        将表间关联关系转换为图结构，便于后续的路径搜索。
        图是无向的，因为 A JOIN B 和 B JOIN A 都是可行的。
        """
        for relation in self.relations:
            # 添加双向边
            self.join_graph[relation.left_table].append(
                (relation.right_table, relation)
            )
            # 反向边（交换左右表）
            reverse_relation = TableRelation(
                left_table=relation.right_table,
                right_table=relation.left_table,
                join_type=relation.join_type,
                join_condition=relation.join_condition,
                description=relation.description
            )
            self.join_graph[relation.right_table].append(
                (relation.left_table, reverse_relation)
            )

    def find_join_path(self, required_tables: Set[str]) -> List[TableRelation]:
        """
        给定一组需要的表，找到连接它们的最短 JOIN 路径

        使用 BFS（广度优先搜索）在关联图上搜索最短路径。
        这是一个最小生成树问题的简化版本。

        参数:
            required_tables: 需要连接的表集合

        返回:
            TableRelation 列表，表示 JOIN 路径

        示例:
            required_tables = {"dwd_order_detail", "dim_store"}
            返回: [TableRelation(dwd_order_detail, dim_store, "LEFT", "...")]

        算法说明:
        1. 选择一个起始表
        2. 使用 BFS 找到到达其他所有表的最短路径
        3. 收集路径上的所有关联关系
        """
        if len(required_tables) <= 1:
            return []

        required_tables = set(required_tables)

        # 选择起始表（优先选择事实表，通常是 dwd_ 开头的表）
        start_table = self._select_start_table(required_tables)

        # 使用 BFS 找到连接所有表的路径
        join_path = []
        visited = {start_table}
        remaining = required_tables - visited

        while remaining:
            # 找到从已访问表到未访问表的最短路径
            next_relation = self._find_next_join(visited, remaining)

            if next_relation is None:
                # 无法找到连接路径，可能是配置缺失
                print(f"警告: 无法找到连接表的路径: {remaining}")
                break

            join_path.append(next_relation)
            visited.add(next_relation.right_table)
            remaining.discard(next_relation.right_table)

        return join_path

    def _select_start_table(self, tables: Set[str]) -> str:
        """
        选择起始表

        优先选择事实表（通常是 dwd_ 或 fact_ 开头的表），
        因为事实表通常是星型模型的中心。
        """
        for table in tables:
            if table.startswith("dwd_") or table.startswith("fact_"):
                return table

        # 如果没有事实表，返回第一个表
        return next(iter(tables))

    def _find_next_join(self, visited: Set[str], remaining: Set[str]) -> Optional[TableRelation]:
        """
        使用 BFS 找到从已访问表到未访问表的最短路径

        参数:
            visited: 已访问的表集合
            remaining: 待访问的表集合

        返回:
            下一个 JOIN 关系，或 None
        """
        # BFS 队列: (当前表, 路径)
        queue = deque()
        for table in visited:
            queue.append((table, []))

        seen = set(visited)

        while queue:
            current_table, path = queue.popleft()

            # 遍历邻接表
            for neighbor, relation in self.join_graph.get(current_table, []):
                if neighbor in remaining:
                    # 找到目标表
                    if path:
                        # 如果有中间路径，返回第一个关系
                        return path[0]
                    else:
                        return relation

                if neighbor not in seen:
                    seen.add(neighbor)
                    new_path = path + [relation]
                    queue.append((neighbor, new_path))

        return None

    def get_table_for_column(self, column_name: str) -> Optional[str]:
        """
        根据列名反查所属表

        参数:
            column_name: 列名

        返回:
            表名，或 None
        """
        for table_name, table_info in self.tables.items():
            if column_name in table_info.columns:
                return table_name
        return None

    def get_table_info(self, table_name: str) -> Optional[TableInfo]:
        """
        获取表信息

        参数:
            table_name: 表名

        返回:
            TableInfo 对象，或 None
        """
        return self.tables.get(table_name)

    def list_tables(self) -> List[str]:
        """
        获取所有表名列表
        """
        return list(self.tables.keys())


# ============================================================
# 使用示例
# ============================================================
if __name__ == "__main__":
    # 初始化逻辑模型
    model = LogicalModel("./config/semantic_config.yaml")

    # 测试表信息
    print("=== 表信息 ===")
    for table_name in model.list_tables():
        table = model.get_table_info(table_name)
        print(f"{table.name}: {table.description or '无描述'}")

    # 测试 JOIN 路径
    print("\n=== JOIN 路径测试 ===")

    # 测试1: 订单表 + 门店表
    tables1 = {"dwd_order_detail", "dim_store"}
    path1 = model.find_join_path(tables1)
    print(f"表: {tables1}")
    print(f"JOIN 路径: {[str(r) for r in path1]}")

    # 测试2: 订单表 + 门店表 + 商品表
    tables2 = {"dwd_order_detail", "dim_store", "dim_product"}
    path2 = model.find_join_path(tables2)
    print(f"\n表: {tables2}")
    print(f"JOIN 路径: {[str(r) for r in path2]}")

    # 测试列名反查
    print("\n=== 列名反查 ===")
    test_columns = ["order_id", "store_name", "category_l1"]
    for col in test_columns:
        table = model.get_table_for_column(col)
        print(f"列 '{col}' 属于表: {table}")
