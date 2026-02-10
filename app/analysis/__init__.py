# ============================================================
# app/analysis/__init__.py
# 分析模块初始化文件
# ============================================================

"""
分析模块

包含归因分析等高级分析功能。
"""

from app.analysis.attribution import AttributionEngine

__all__ = ["AttributionEngine"]
