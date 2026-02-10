# ============================================================
# app/semantic_layer/permission.py
# 行级 / 列级权限管控
#
# 功能说明:
# 数据权限管控确保所有查询结果不越权。这是企业级数据平台的
# 必备功能，防止用户访问未授权的数据。
#
# 权限类型:
# 1. 列级权限: 用户可查哪些指标/维度
# 2. 行级权限: 用户可查哪些数据范围（如只能看自己所属区域）
#
# 实现方式:
# - 列级权限: 在查询前校验，不允许的指标/维度直接拒绝
# - 行级权限: 在 SQL 的 WHERE 子句中追加过滤条件
# ============================================================

import yaml
from typing import Dict, List, Set, Optional, Any
from dataclasses import dataclass, field


class PermissionDenied(Exception):
    """
    权限拒绝异常

    当用户尝试访问未授权的数据时抛出此异常。
    """
    pass


@dataclass
class UserPermission:
    """
    用户权限定义

    属性说明:
    - user_id: 用户 ID
    - role_name: 角色名称
    - allowed_metrics: 允许访问的指标集合（None 表示全部允许）
    - allowed_dimensions: 允许访问的维度集合（None 表示全部允许）
    - row_filter: 行级过滤条件（SQL WHERE 子句片段）
    """
    user_id: str
    role_name: str = ""
    allowed_metrics: Optional[Set[str]] = None
    allowed_dimensions: Optional[Set[str]] = None
    row_filter: Optional[str] = None


class PermissionChecker:
    """
    权限检查器

    主要职责:
    1. 加载用户权限配置
    2. 校验列级权限（指标/维度访问权限）
    3. 生成行级权限过滤条件

    使用流程:
    1. 初始化时加载权限配置
    2. SQLAssembler 调用 check() 校验列级权限
    3. SQLAssembler 调用 get_row_filter() 获取行级过滤条件
    """

    def __init__(self, config_path: str = None, permission_config: Dict = None):
        """
        初始化权限检查器

        参数:
            config_path: 配置文件路径
            permission_config: 直接传入的权限配置字典
        """
        self.permissions: Dict[str, UserPermission] = {}

        if config_path:
            self._load_from_config(config_path)
        elif permission_config:
            self._load_from_dict(permission_config)

    def _load_from_config(self, config_path: str):
        """
        从配置文件加载权限配置

        配置文件格式:
        permissions:
          user_roles:
            - user_id: "manager_guilin"
              role_name: "桂林区域经理"
              allowed_metrics: ["销售额", "订单量"]
              allowed_dimensions: ["门店", "月份"]
              row_filter: "dim_store.city_name = '桂林'"
        """
        try:
            with open(config_path, 'r', encoding='utf-8') as f:
                config = yaml.safe_load(f)
        except FileNotFoundError:
            print(f"警告: 配置文件不存在 {config_path}")
            return
        except yaml.YAMLError as e:
            print(f"警告: YAML 解析错误 {e}")
            return

        permissions_config = config.get("permissions", {})
        user_roles = permissions_config.get("user_roles", [])

        for role in user_roles:
            user_id = role.get("user_id", "")
            if not user_id:
                continue

            # 处理 allowed_metrics
            allowed_metrics = role.get("allowed_metrics")
            if allowed_metrics is not None:
                allowed_metrics = set(allowed_metrics)

            # 处理 allowed_dimensions
            allowed_dimensions = role.get("allowed_dimensions")
            if allowed_dimensions is not None:
                allowed_dimensions = set(allowed_dimensions)

            permission = UserPermission(
                user_id=user_id,
                role_name=role.get("role_name", ""),
                allowed_metrics=allowed_metrics,
                allowed_dimensions=allowed_dimensions,
                row_filter=role.get("row_filter")
            )
            self.permissions[user_id] = permission

    def _load_from_dict(self, permission_config: Dict):
        """
        从字典加载权限配置
        """
        for user_id, config in permission_config.items():
            allowed_metrics = config.get("allowed_metrics")
            if allowed_metrics is not None:
                allowed_metrics = set(allowed_metrics)

            allowed_dimensions = config.get("allowed_dimensions")
            if allowed_dimensions is not None:
                allowed_dimensions = set(allowed_dimensions)

            permission = UserPermission(
                user_id=user_id,
                role_name=config.get("role_name", ""),
                allowed_metrics=allowed_metrics,
                allowed_dimensions=allowed_dimensions,
                row_filter=config.get("row_filter")
            )
            self.permissions[user_id] = permission

    def check(self, user: str, metrics: List[str], dimensions: List[str] = None):
        """
        列级权限校验

        检查用户是否有权查询指定的指标和维度。
        如果无权，抛出 PermissionDenied 异常。

        参数:
            user: 用户 ID
            metrics: 要查询的指标列表
            dimensions: 要查询的维度列表

        异常:
            PermissionDenied: 当用户无权访问某个指标或维度时
        """
        permission = self.permissions.get(user)

        # 如果用户没有配置权限，默认允许（可以改为默认拒绝）
        if not permission:
            return

        # 校验指标权限
        if permission.allowed_metrics is not None:
            for metric in metrics:
                if metric not in permission.allowed_metrics:
                    raise PermissionDenied(
                        f"用户 '{user}' 无权查询指标: {metric}。"
                        f"允许的指标: {', '.join(permission.allowed_metrics)}"
                    )

        # 校验维度权限
        if dimensions and permission.allowed_dimensions is not None:
            for dim in dimensions:
                if dim not in permission.allowed_dimensions:
                    raise PermissionDenied(
                        f"用户 '{user}' 无权查询维度: {dim}。"
                        f"允许的维度: {', '.join(permission.allowed_dimensions)}"
                    )

    def get_row_filter(self, user: str) -> Optional[str]:
        """
        获取行级权限过滤条件

        返回需要追加到 SQL WHERE 子句的条件。
        例如，区域经理只能查自己管辖的门店数据。

        参数:
            user: 用户 ID

        返回:
            SQL WHERE 条件片段，如 "dim_store.city_name = '桂林'"
            如果没有行级限制，返回 None
        """
        permission = self.permissions.get(user)

        if permission and permission.row_filter:
            return permission.row_filter

        return None

    def get_user_permission(self, user: str) -> Optional[UserPermission]:
        """
        获取用户的完整权限信息

        参数:
            user: 用户 ID

        返回:
            UserPermission 对象，或 None
        """
        return self.permissions.get(user)

    def list_users(self) -> List[str]:
        """
        获取所有配置了权限的用户列表
        """
        return list(self.permissions.keys())

    def has_metric_permission(self, user: str, metric: str) -> bool:
        """
        检查用户是否有权访问指定指标

        参数:
            user: 用户 ID
            metric: 指标名称

        返回:
            True 如果有权限，否则 False
        """
        permission = self.permissions.get(user)

        if not permission:
            return True  # 未配置权限默认允许

        if permission.allowed_metrics is None:
            return True  # None 表示全部允许

        return metric in permission.allowed_metrics

    def has_dimension_permission(self, user: str, dimension: str) -> bool:
        """
        检查用户是否有权访问指定维度

        参数:
            user: 用户 ID
            dimension: 维度名称

        返回:
            True 如果有权限，否则 False
        """
        permission = self.permissions.get(user)

        if not permission:
            return True

        if permission.allowed_dimensions is None:
            return True

        return dimension in permission.allowed_dimensions


# ============================================================
# 使用示例
# ============================================================
if __name__ == "__main__":
    # 初始化权限检查器
    checker = PermissionChecker("./config/semantic_config.yaml")

    # 列出所有用户
    print("=== 配置的用户 ===")
    for user in checker.list_users():
        perm = checker.get_user_permission(user)
        print(f"- {user} ({perm.role_name})")

    # 测试列级权限
    print("\n=== 列级权限测试 ===")
    test_cases = [
        ("manager_guilin", ["销售额", "订单量"], ["门店"]),
        ("manager_guilin", ["退款金额"], ["门店"]),  # 应该失败
        ("analyst", ["销售额", "退款金额"], ["门店", "城市"]),
    ]

    for user, metrics, dims in test_cases:
        try:
            checker.check(user, metrics, dims)
            print(f"✓ {user} 可以查询 {metrics}")
        except PermissionDenied as e:
            print(f"✗ {e}")

    # 测试行级权限
    print("\n=== 行级权限测试 ===")
    for user in checker.list_users():
        row_filter = checker.get_row_filter(user)
        print(f"{user}: {row_filter or '无行级限制'}")
