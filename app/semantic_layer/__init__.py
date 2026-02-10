# ============================================================
# app/semantic_layer/__init__.py
# 语义层模块初始化文件
# ============================================================

"""
语义层模块

这是整个系统的核心，包含:
- 指标元数据注册中心
- 维度元数据注册中心
- 逻辑数据模型
- 确定性 SQL 组装引擎
- 语义函数库
- 权限管控
"""

from app.semantic_layer.metric_registry import MetricRegistry
from app.semantic_layer.dimension_registry import DimensionRegistry
from app.semantic_layer.logical_model import LogicalModel
from app.semantic_layer.sql_assembler import SQLAssembler
from app.semantic_layer.semantic_functions import SemanticFunctions
from app.semantic_layer.permission import PermissionChecker

__all__ = [
    "MetricRegistry",
    "DimensionRegistry",
    "LogicalModel",
    "SQLAssembler",
    "SemanticFunctions",
    "PermissionChecker"
]
