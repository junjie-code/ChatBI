# ============================================================
# app/semantic_layer/dimension_registry.py
# 维度元数据注册中心
#
# 维度是分析数据的视角，如按门店、按时间、按商品类目等。
# 与指标注册中心类似，维度注册中心管理所有维度的元数据，
# 确保 SQL 生成的确定性。
#
# 维度的特点:
# 1. 维度通常来自维度表（dim_xxx）
# 2. 维度可能有层级关系（如 省份 → 城市 → 门店）
# 3. 维度值可能是有限枚举的（如门店名称列表）
# ============================================================

import yaml
from typing import Dict, List, Optional, Any
from dataclasses import dataclass, field
from difflib import SequenceMatcher


@dataclass
class DimensionDefinition:
    """
    单个维度的完整元数据定义

    属性说明:
    - name: 维度名称，用于匹配用户查询（如"门店"）
    - display_name: 展示名称
    - description: 维度描述
    - source_table: 数据来源表（通常是维度表）
    - source_column: 数据来源列
    - dimension_values: 维度值枚举（可选），用于校验用户输入
    - hierarchy: 层级关系，定义上卷/下钻路径
    """
    name: str
    display_name: str = ""
    description: str = ""
    source_table: str = ""
    source_column: str = ""
    dimension_values: List[str] = field(default_factory=list)
    hierarchy: List[str] = field(default_factory=list)

    def __post_init__(self):
        """初始化后处理"""
        if not self.display_name:
            self.display_name = self.name


class DimensionRegistry:
    """
    维度注册中心

    主要职责:
    1. 从配置文件加载维度定义
    2. 提供维度查询接口（精确匹配、模糊匹配）
    3. 校验维度值是否合法
    4. 提供维度层级信息（用于上卷/下钻）

    使用流程:
    1. 初始化时从 YAML 配置加载所有维度
    2. IntentParser 调用 exists() 校验 LLM 提取的维度
    3. SQLAssembler 调用 get() 获取维度的表和列信息
    """

    def __init__(self, config_path: str):
        """
        初始化维度注册中心

        参数:
            config_path: 语义层配置文件路径（semantic_config.yaml）
        """
        self.dimensions: Dict[str, DimensionDefinition] = {}
        self._load_from_config(config_path)

    def _load_from_config(self, config_path: str):
        """
        从 YAML 配置文件加载所有维度定义

        配置文件格式示例:
        dimensions:
          - name: "门店"
            source_table: "dim_store"
            source_column: "store_name"
            dimension_values: ["桂林旗舰店", "南宁万象城店"]
            hierarchy: ["省份", "城市", "门店"]
        """
        try:
            with open(config_path, 'r', encoding='utf-8') as f:
                config = yaml.safe_load(f)
        except FileNotFoundError:
            print(f"警告: 配置文件不存在 {config_path}，使用空配置")
            config = {"dimensions": []}
        except yaml.YAMLError as e:
            print(f"警告: YAML 解析错误 {e}，使用空配置")
            config = {"dimensions": []}

        # 解析每个维度定义
        for dim_cfg in config.get("dimensions", []):
            dimension = DimensionDefinition(
                name=dim_cfg.get("name", ""),
                display_name=dim_cfg.get("display_name", ""),
                description=dim_cfg.get("description", ""),
                source_table=dim_cfg.get("source_table", ""),
                source_column=dim_cfg.get("source_column", ""),
                dimension_values=dim_cfg.get("dimension_values", []),
                hierarchy=dim_cfg.get("hierarchy", [])
            )
            self.dimensions[dimension.name] = dimension

    def get(self, dim_name: str) -> Optional[DimensionDefinition]:
        """
        精确获取维度定义

        参数:
            dim_name: 维度名称

        返回:
            DimensionDefinition 对象，不存在则返回 None
        """
        return self.dimensions.get(dim_name)

    def exists(self, dim_name: str) -> bool:
        """
        检查维度是否存在

        参数:
            dim_name: 维度名称

        返回:
            True 如果维度存在，否则 False
        """
        return dim_name in self.dimensions

    def fuzzy_match(self, query: str, threshold: float = 0.6) -> Optional[str]:
        """
        模糊匹配维度名称

        当 LLM 提取的维度名与注册名不完全一致时，
        通过字符串相似度找到最接近的维度。

        示例:
        - "店铺" → "门店"
        - "分类" → "商品类目"

        参数:
            query: 查询的维度名
            threshold: 相似度阈值

        返回:
            最匹配的维度名，或 None
        """
        best_match = None
        best_score = 0

        for name in self.dimensions:
            score = SequenceMatcher(None, query, name).ratio()

            if score > best_score and score >= threshold:
                best_match = name
                best_score = score

        return best_match

    def validate_dimension_value(self, dim_name: str, value: str) -> bool:
        """
        校验维度值是否在合法枚举内

        例如，校验 "桂林" 是否属于 "门店" 维度的合法值。

        参数:
            dim_name: 维度名称
            value: 维度值

        返回:
            True 如果值合法或维度无枚举限制
        """
        dim = self.get(dim_name)
        if not dim:
            return False

        # 如果没有定义枚举值，默认通过
        if not dim.dimension_values:
            return True

        # 检查值是否在枚举中
        return value in dim.dimension_values

    def list_dimension_names(self) -> List[str]:
        """
        获取所有维度名称列表

        返回:
            维度名称列表
        """
        return list(self.dimensions.keys())

    def list_dimension_names_with_desc(self) -> str:
        """
        格式化输出所有维度名+描述

        这个方法生成的文本会注入到 LLM prompt 中，
        让 LLM 知道有哪些可用的维度。

        返回格式:
        - 门店: 零售门店，最细粒度的销售单元
        - 城市: 门店所在城市
        """
        lines = []
        for name, dim in self.dimensions.items():
            desc = dim.description or dim.display_name or name
            line = f"- {name}: {desc}"

            # 如果有枚举值，展示部分示例
            if dim.dimension_values:
                examples = dim.dimension_values[:3]
                line += f"（如: {', '.join(examples)}）"

            lines.append(line)

        return "\n".join(lines)

    def get_hierarchy(self, dim_name: str) -> List[str]:
        """
        获取维度的层级关系

        层级关系用于上卷（roll-up）和下钻（drill-down）操作。
        例如，从"门店"上卷到"城市"，或从"城市"下钻到"门店"。

        参数:
            dim_name: 维度名称

        返回:
            层级列表，从粗到细排列
        """
        dim = self.get(dim_name)
        if dim and dim.hierarchy:
            return dim.hierarchy
        return [dim_name]

    def get_parent_dimension(self, dim_name: str) -> Optional[str]:
        """
        获取维度的父级维度（用于上卷）

        参数:
            dim_name: 维度名称

        返回:
            父级维度名，如果没有则返回 None
        """
        hierarchy = self.get_hierarchy(dim_name)
        if len(hierarchy) <= 1:
            return None

        try:
            idx = hierarchy.index(dim_name)
            if idx > 0:
                return hierarchy[idx - 1]
        except ValueError:
            pass

        return None

    def get_child_dimension(self, dim_name: str) -> Optional[str]:
        """
        获取维度的子级维度（用于下钻）

        参数:
            dim_name: 维度名称

        返回:
            子级维度名，如果没有则返回 None
        """
        hierarchy = self.get_hierarchy(dim_name)
        if len(hierarchy) <= 1:
            return None

        try:
            idx = hierarchy.index(dim_name)
            if idx < len(hierarchy) - 1:
                return hierarchy[idx + 1]
        except ValueError:
            pass

        return None


# ============================================================
# 使用示例
# ============================================================
if __name__ == "__main__":
    # 初始化注册中心
    registry = DimensionRegistry("./config/semantic_config.yaml")

    # 测试精确查询
    print("=== 精确查询测试 ===")
    dim = registry.get("门店")
    if dim:
        print(f"维度名: {dim.name}")
        print(f"来源表: {dim.source_table}")
        print(f"来源列: {dim.source_column}")
        print(f"层级: {dim.hierarchy}")

    # 测试模糊匹配
    print("\n=== 模糊匹配测试 ===")
    test_queries = ["店铺", "分类", "时间"]
    for q in test_queries:
        match = registry.fuzzy_match(q)
        print(f"'{q}' → '{match}'")

    # 测试维度值校验
    print("\n=== 维度值校验测试 ===")
    test_values = [("门店", "桂林旗舰店"), ("门店", "不存在的店"), ("城市", "桂林")]
    for dim_name, value in test_values:
        valid = registry.validate_dimension_value(dim_name, value)
        print(f"{dim_name}='{value}' → {'有效' if valid else '无效'}")

    # 测试层级关系
    print("\n=== 层级关系测试 ===")
    print(f"门店的层级: {registry.get_hierarchy('门店')}")
    print(f"门店的父级: {registry.get_parent_dimension('门店')}")
    print(f"城市的子级: {registry.get_child_dimension('城市')}")

    # 测试维度列表
    print("\n=== 维度列表 ===")
    print(registry.list_dimension_names_with_desc())
