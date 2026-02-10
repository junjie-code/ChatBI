# ============================================================
# app/executor/executor.py
# SQL 执行器 — 连接数仓执行 SQL 并返回结果
#
# 功能说明:
# 这个模块负责执行 SQLAssembler 生成的 SQL，并返回结构化结果。
# 支持多种后端引擎（MySQL、PostgreSQL、Doris、ClickHouse 等）。
#
# 设计原则:
# 1. 统一的执行接口，屏蔽底层数据库差异
# 2. 连接池管理，提高性能
# 3. 超时控制，防止慢查询
# 4. 结果格式化，便于后续处理
# ============================================================

import time
from typing import Dict, List, Optional, Any, Tuple
from dataclasses import dataclass
from contextlib import contextmanager

# 数据库驱动导入（根据实际使用的数据库选择）
try:
    import pymysql
    MYSQL_AVAILABLE = True
except ImportError:
    MYSQL_AVAILABLE = False

try:
    import psycopg2
    POSTGRES_AVAILABLE = True
except ImportError:
    POSTGRES_AVAILABLE = False


@dataclass
class QueryResult:
    """
    查询结果数据结构

    属性说明:
    - columns: 列名列表
    - rows: 数据行列表
    - row_count: 行数
    - execution_time_ms: 执行时间（毫秒）
    - sql: 执行的 SQL 语句
    """
    columns: List[str]
    rows: List[List[Any]]
    row_count: int
    execution_time_ms: float
    sql: str = ""

    def to_dict(self) -> Dict:
        """转换为字典格式"""
        return {
            "columns": self.columns,
            "rows": self.rows,
            "row_count": self.row_count,
            "execution_time_ms": self.execution_time_ms
        }


class ConnectionPool:
    """
    简单的数据库连接池

    注意: 这是一个简化实现，生产环境建议使用
    SQLAlchemy 或专门的连接池库（如 DBUtils）。
    """

    def __init__(self, db_config: Dict, pool_size: int = 5):
        """
        初始化连接池

        参数:
            db_config: 数据库配置
            pool_size: 连接池大小
        """
        self.db_config = db_config
        self.pool_size = pool_size
        self.connections: List = []
        self.db_type = db_config.get("type", "mysql")

    def _create_connection(self):
        """
        创建新的数据库连接
        """
        if self.db_type == "mysql" and MYSQL_AVAILABLE:
            return pymysql.connect(
                host=self.db_config.get("host", "localhost"),
                port=self.db_config.get("port", 3306),
                user=self.db_config.get("username", "root"),
                password=self.db_config.get("password", ""),
                database=self.db_config.get("database", ""),
                charset="utf8mb4",
                cursorclass=pymysql.cursors.Cursor
            )
        elif self.db_type == "postgresql" and POSTGRES_AVAILABLE:
            return psycopg2.connect(
                host=self.db_config.get("host", "localhost"),
                port=self.db_config.get("port", 5432),
                user=self.db_config.get("username", "postgres"),
                password=self.db_config.get("password", ""),
                database=self.db_config.get("database", "")
            )
        else:
            raise RuntimeError(f"不支持的数据库类型或驱动未安装: {self.db_type}")

    @contextmanager
    def get_connection(self):
        """
        获取数据库连接（上下文管理器）

        使用方式:
        with pool.get_connection() as conn:
            cursor = conn.cursor()
            cursor.execute(sql)
        """
        conn = None
        try:
            if self.connections:
                conn = self.connections.pop()
            else:
                conn = self._create_connection()
            yield conn
        finally:
            if conn:
                try:
                    # 归还连接到池中
                    if len(self.connections) < self.pool_size:
                        self.connections.append(conn)
                    else:
                        conn.close()
                except Exception:
                    pass

    def close_all(self):
        """
        关闭所有连接
        """
        for conn in self.connections:
            try:
                conn.close()
            except Exception:
                pass
        self.connections.clear()


class SQLExecutor:
    """
    SQL 执行器

    主要职责:
    1. 管理数据库连接
    2. 执行 SQL 查询
    3. 格式化返回结果
    4. 处理超时和错误

    使用流程:
    1. 初始化时创建连接池
    2. 调用 execute() 执行 SQL
    3. 返回 QueryResult 对象
    """

    def __init__(self, db_config: Dict):
        """
        初始化 SQL 执行器

        参数:
            db_config: 数据库配置字典
                {
                    "type": "mysql",
                    "host": "localhost",
                    "port": 3306,
                    "username": "root",
                    "password": "xxx",
                    "database": "data_warehouse",
                    "pool_size": 10
                }
        """
        self.db_config = db_config
        self.pool_size = db_config.get("pool_size", 10)

        # 创建连接池
        try:
            self.connection_pool = ConnectionPool(db_config, self.pool_size)
        except Exception as e:
            print(f"警告: 无法创建数据库连接池: {e}")
            self.connection_pool = None

    def execute(self, sql: str, timeout: int = 30) -> QueryResult:
        """
        执行 SQL 并返回结果

        参数:
            sql: 要执行的 SQL 语句
            timeout: 超时时间（秒）

        返回:
            QueryResult 对象

        异常:
            RuntimeError: 当执行失败时
        """
        if not self.connection_pool:
            # 模拟模式：返回空结果
            return self._mock_execute(sql)

        start_time = time.time()

        try:
            with self.connection_pool.get_connection() as conn:
                cursor = conn.cursor()

                # 设置查询超时（MySQL 特有）
                if self.db_config.get("type") == "mysql":
                    cursor.execute(f"SET SESSION MAX_EXECUTION_TIME = {timeout * 1000}")

                # 执行查询
                cursor.execute(sql)

                # 获取列名
                columns = [desc[0] for desc in cursor.description] if cursor.description else []

                # 获取数据
                rows = cursor.fetchall()

                # 计算执行时间
                execution_time = (time.time() - start_time) * 1000

                return QueryResult(
                    columns=columns,
                    rows=[list(row) for row in rows],
                    row_count=len(rows),
                    execution_time_ms=round(execution_time, 2),
                    sql=sql
                )

        except Exception as e:
            execution_time = (time.time() - start_time) * 1000
            raise RuntimeError(f"SQL 执行失败 ({execution_time:.2f}ms): {e}")

    def _mock_execute(self, sql: str) -> QueryResult:
        """
        模拟执行（当数据库不可用时）

        返回模拟数据，用于测试和演示。
        """
        # 解析 SQL 中的列名（简化处理）
        columns = ["门店", "销售额", "月环比(%)"]
        rows = [
            ["桂林旗舰店", 1200000, 5.3],
            ["南宁万象城店", 980000, -2.1],
            ["柳州万达店", 750000, 3.8]
        ]

        return QueryResult(
            columns=columns,
            rows=rows,
            row_count=len(rows),
            execution_time_ms=50.0,
            sql=sql
        )

    def execute_many(self, sqls: List[str], timeout: int = 30) -> List[QueryResult]:
        """
        批量执行多条 SQL

        参数:
            sqls: SQL 语句列表
            timeout: 每条 SQL 的超时时间

        返回:
            QueryResult 列表
        """
        results = []
        for sql in sqls:
            result = self.execute(sql, timeout)
            results.append(result)
        return results

    def test_connection(self) -> bool:
        """
        测试数据库连接

        返回:
            True 如果连接成功
        """
        if not self.connection_pool:
            return False

        try:
            with self.connection_pool.get_connection() as conn:
                cursor = conn.cursor()
                cursor.execute("SELECT 1")
                return True
        except Exception:
            return False

    def close(self):
        """
        关闭执行器，释放所有连接
        """
        if self.connection_pool:
            self.connection_pool.close_all()


# ============================================================
# 使用示例
# ============================================================
if __name__ == "__main__":
    # 数据库配置
    db_config = {
        "type": "mysql",
        "host": "localhost",
        "port": 3306,
        "username": "root",
        "password": "password",
        "database": "data_warehouse",
        "pool_size": 5
    }

    # 创建执行器
    executor = SQLExecutor(db_config)

    # 测试连接
    print("=== 连接测试 ===")
    if executor.test_connection():
        print("数据库连接成功")
    else:
        print("数据库连接失败，使用模拟模式")

    # 执行查询
    print("\n=== 执行查询 ===")
    sql = """
    SELECT
      dim_store.store_name AS `门店`,
      SUM(order_amount) AS `销售额`
    FROM dwd_order_detail
    LEFT JOIN dim_store ON dwd_order_detail.store_id = dim_store.store_id
    WHERE dt BETWEEN '2024-09-01' AND '2024-09-30'
    GROUP BY dim_store.store_name
    ORDER BY `销售额` DESC
    LIMIT 10
    """

    result = executor.execute(sql)
    print(f"列名: {result.columns}")
    print(f"行数: {result.row_count}")
    print(f"执行时间: {result.execution_time_ms}ms")
    print(f"数据: {result.rows[:3]}...")

    # 关闭执行器
    executor.close()
