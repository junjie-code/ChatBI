# ============================================================
# app/main.py
# FastAPI 入口 — 智能问数 Agent 的 Web API 服务
#
# 功能说明:
# 这是整个系统的入口点，提供 RESTful API 接口。
# 用户通过 HTTP 请求发送自然语言问题，系统返回查询结果和自然语言回答。
#
# API 端点:
# - POST /ask: 主问答接口
# - GET /health: 健康检查
# - GET /metrics: 获取可用指标列表
# - GET /dimensions: 获取可用维度列表
#
# 请求流程:
# 1. 接收用户问题
# 2. 动态 Few-shot 检索
# 3. LLM 意图解析
# 4. MQL 构建
# 5. SQL 组装
# 6. SQL 执行
# 7. 结果解读
# 8. 返回响应
# ============================================================

import os
import yaml
from typing import Dict, List, Optional, Any
from dataclasses import dataclass

# FastAPI 相关导入
try:
    from fastapi import FastAPI, HTTPException, Depends
    from fastapi.middleware.cors import CORSMiddleware
    from pydantic import BaseModel
    FASTAPI_AVAILABLE = True
except ImportError:
    FASTAPI_AVAILABLE = False
    print("警告: FastAPI 未安装，API 服务不可用")

# 导入各模块
from app.retrieval.example_store import ExampleStore
from app.agent.intent_parser import IntentParser, MockLLMClient
from app.agent.mql_builder import MQLBuilder
from app.agent.answer_agent import AnswerAgent, MockAnswerLLM
from app.semantic_layer.metric_registry import MetricRegistry
from app.semantic_layer.dimension_registry import DimensionRegistry
from app.semantic_layer.logical_model import LogicalModel
from app.semantic_layer.sql_assembler import SQLAssembler
from app.semantic_layer.semantic_functions import SemanticFunctions
from app.semantic_layer.permission import PermissionChecker, PermissionDenied
from app.executor.executor import SQLExecutor
from app.analysis.attribution import AttributionEngine


# ==================== 配置加载 ====================

def load_config(config_path: str = "./config/settings.yaml") -> Dict:
    """
    加载全局配置

    参数:
        config_path: 配置文件路径

    返回:
        配置字典
    """
    try:
        with open(config_path, 'r', encoding='utf-8') as f:
            return yaml.safe_load(f)
    except FileNotFoundError:
        print(f"警告: 配置文件不存在 {config_path}，使用默认配置")
        return {}
    except yaml.YAMLError as e:
        print(f"警告: YAML 解析错误 {e}，使用默认配置")
        return {}


# ==================== 请求/响应模型 ====================

if FASTAPI_AVAILABLE:
    class AskRequest(BaseModel):
        """
        问答请求模型

        属性:
        - question: 用户的自然语言问题
        - user_id: 用户 ID（用于权限校验）
        - debug: 是否返回调试信息
        """
        question: str
        user_id: str = "anonymous"
        debug: bool = False

    class AskResponse(BaseModel):
        """
        问答响应模型

        属性:
        - answer: 自然语言回答
        - data: 查询结果数据
        - explanation: 可解释性信息
        - debug_info: 调试信息（可选）
        """
        answer: str
        data: Dict
        explanation: Dict
        debug_info: Optional[Dict] = None


# ==================== 应用初始化 ====================

class NL2MQL2SQLApp:
    """
    NL2MQL2SQL 应用主类

    封装所有组件的初始化和协调逻辑。
    """

    def __init__(self, config: Dict):
        """
        初始化应用

        参数:
            config: 全局配置字典
        """
        self.config = config

        # 配置路径
        semantic_config_path = config.get("semantic_layer", {}).get(
            "config_path", "./config/semantic_config.yaml"
        )

        # 初始化各组件
        print("正在初始化组件...")

        # 1. 指标和维度注册中心
        self.metric_registry = MetricRegistry(semantic_config_path)
        self.dimension_registry = DimensionRegistry(semantic_config_path)
        print(f"  - 加载了 {len(self.metric_registry.metrics)} 个指标")
        print(f"  - 加载了 {len(self.dimension_registry.dimensions)} 个维度")

        # 2. 逻辑数据模型
        self.logical_model = LogicalModel(semantic_config_path)

        # 3. 语义函数库
        self.semantic_functions = SemanticFunctions(self.metric_registry)

        # 4. 权限检查器
        self.permission_checker = PermissionChecker(semantic_config_path)

        # 5. Few-shot 示例库
        chroma_config = {
            "chroma_db_path": config.get("chroma_db", {}).get("path", "./data/chroma_db"),
            "embedding_model": config.get("embedding", {}).get("model_name", "BAAI/bge-large-zh-v1.5"),
            "collection_name": config.get("chroma_db", {}).get("collection_name", "nl2mql_examples")
        }
        self.example_store = ExampleStore(chroma_config)

        # 加载种子示例
        seed_file = config.get("few_shot", {}).get("seed_file", "./data/examples/seed_examples.json")
        if os.path.exists(seed_file):
            count = self.example_store.load_seed_examples(seed_file)
            print(f"  - 加载了 {count} 个 Few-shot 示例")

        # 6. LLM 客户端（使用模拟客户端，实际部署时替换为真实 LLM）
        self.llm_client = MockLLMClient()
        self.answer_llm = MockAnswerLLM()

        # 7. 意图解析器
        self.intent_parser = IntentParser(
            llm_client=self.llm_client,
            example_store=self.example_store,
            metric_registry=self.metric_registry,
            dimension_registry=self.dimension_registry
        )

        # 8. MQL 构建器
        self.mql_builder = MQLBuilder()

        # 9. SQL 组装器
        self.sql_assembler = SQLAssembler(
            metric_registry=self.metric_registry,
            dimension_registry=self.dimension_registry,
            logical_model=self.logical_model,
            semantic_functions=self.semantic_functions,
            permission_checker=self.permission_checker
        )

        # 10. SQL 执行器
        db_config = config.get("database", {})
        self.sql_executor = SQLExecutor(db_config)

        # 11. 结果解读 Agent
        self.answer_agent = AnswerAgent(self.answer_llm)

        # 12. 归因分析引擎
        self.attribution_engine = AttributionEngine(self.sql_executor)

        print("组件初始化完成！")

    def ask(self, question: str, user_id: str = "anonymous",
            debug: bool = False) -> Dict:
        """
        主问答流程

        参数:
            question: 用户的自然语言问题
            user_id: 用户 ID
            debug: 是否返回调试信息

        返回:
            包含回答和数据的字典
        """
        debug_info = {} if debug else None

        try:
            # Step 1: 意图解析
            parsed_intent = self.intent_parser.parse(question)
            if debug:
                debug_info["parsed_intent"] = {
                    "metrics": parsed_intent.metrics,
                    "dimensions": parsed_intent.dimensions,
                    "filters": parsed_intent.filters,
                    "analysis_type": parsed_intent.analysis_type,
                    "warnings": parsed_intent.warnings
                }

            # Step 2: MQL 构建
            mql = self.mql_builder.build({
                "metrics": parsed_intent.metrics,
                "dimensions": parsed_intent.dimensions,
                "filters": parsed_intent.filters,
                "time_range": parsed_intent.time_range,
                "analysis_type": parsed_intent.analysis_type,
                "having": parsed_intent.having,
                "order_by": parsed_intent.order_by,
                "limit": parsed_intent.limit
            })
            if debug:
                debug_info["mql"] = mql.to_dict()

            # Step 3: SQL 组装
            user_context = {"user_id": user_id}
            assemble_result = self.sql_assembler.assemble(
                mql.to_dict(), user_context
            )
            if debug:
                debug_info["sql"] = assemble_result.sql

            # Step 4: SQL 执行
            query_result = self.sql_executor.execute(assemble_result.sql)
            if debug:
                debug_info["execution_time_ms"] = query_result.execution_time_ms

            # Step 5: 结果解读
            answer_result = self.answer_agent.generate_answer(
                user_question=question,
                query_result=query_result.to_dict(),
                explanation=assemble_result.explanation
            )

            return {
                "answer": answer_result.answer,
                "data": query_result.to_dict(),
                "explanation": assemble_result.explanation,
                "debug_info": debug_info
            }

        except PermissionDenied as e:
            return {
                "answer": f"权限不足: {str(e)}",
                "data": {},
                "explanation": {},
                "debug_info": debug_info
            }
        except Exception as e:
            return {
                "answer": f"查询失败: {str(e)}",
                "data": {},
                "explanation": {},
                "debug_info": debug_info
            }


# ==================== FastAPI 应用 ====================

# 加载配置
config = load_config()

# 创建应用实例
nl2mql2sql_app = NL2MQL2SQLApp(config)

# 创建 FastAPI 应用
if FASTAPI_AVAILABLE:
    app = FastAPI(
        title="智能问数 Agent API",
        description="NL2MQL2SQL 架构的智能问数系统",
        version="1.0.0"
    )

    # 配置 CORS
    if config.get("server", {}).get("cors_enabled", True):
        app.add_middleware(
            CORSMiddleware,
            allow_origins=config.get("server", {}).get("cors_origins", ["*"]),
            allow_credentials=True,
            allow_methods=["*"],
            allow_headers=["*"],
        )

    @app.get("/health")
    async def health_check():
        """
        健康检查接口

        返回服务状态信息。
        """
        return {
            "status": "healthy",
            "metrics_count": len(nl2mql2sql_app.metric_registry.metrics),
            "dimensions_count": len(nl2mql2sql_app.dimension_registry.dimensions)
        }

    @app.post("/ask", response_model=AskResponse)
    async def ask(request: AskRequest):
        """
        主问答接口

        接收用户的自然语言问题，返回查询结果和自然语言回答。

        请求示例:
        {
            "question": "桂林门店9月销售额及月环比",
            "user_id": "manager_guilin",
            "debug": false
        }

        响应示例:
        {
            "answer": "桂林门店9月销售额为120万元，月环比增长5.3%。",
            "data": {"columns": [...], "rows": [...]},
            "explanation": {"metrics_used": [...], ...}
        }
        """
        result = nl2mql2sql_app.ask(
            question=request.question,
            user_id=request.user_id,
            debug=request.debug
        )
        return AskResponse(**result)

    @app.get("/metrics")
    async def list_metrics():
        """
        获取可用指标列表

        返回所有已注册的指标及其描述。
        """
        metrics = []
        for name, metric in nl2mql2sql_app.metric_registry.metrics.items():
            metrics.append({
                "name": name,
                "display_name": metric.display_name,
                "description": metric.description,
                "unit": metric.unit
            })
        return {"metrics": metrics}

    @app.get("/dimensions")
    async def list_dimensions():
        """
        获取可用维度列表

        返回所有已注册的维度及其描述。
        """
        dimensions = []
        for name, dim in nl2mql2sql_app.dimension_registry.dimensions.items():
            dimensions.append({
                "name": name,
                "display_name": dim.display_name,
                "description": dim.description,
                "hierarchy": dim.hierarchy
            })
        return {"dimensions": dimensions}


# ==================== 命令行入口 ====================

def main():
    """
    命令行入口

    支持两种模式:
    1. 启动 API 服务: python -m app.main serve
    2. 交互式问答: python -m app.main interactive
    """
    import sys

    if len(sys.argv) > 1 and sys.argv[1] == "serve":
        # 启动 API 服务
        if FASTAPI_AVAILABLE:
            import uvicorn
            host = config.get("server", {}).get("host", "0.0.0.0")
            port = config.get("server", {}).get("port", 8000)
            print(f"启动 API 服务: http://{host}:{port}")
            uvicorn.run(app, host=host, port=port)
        else:
            print("错误: FastAPI 未安装，无法启动 API 服务")
            print("请运行: pip install fastapi uvicorn")
    else:
        # 交互式问答模式
        print("=" * 60)
        print("智能问数 Agent - 交互式模式")
        print("输入自然语言问题，系统将返回查询结果")
        print("输入 'quit' 或 'exit' 退出")
        print("=" * 60)

        while True:
            try:
                question = input("\n请输入问题: ").strip()

                if question.lower() in ["quit", "exit", "q"]:
                    print("再见！")
                    break

                if not question:
                    continue

                print("\n正在处理...")
                result = nl2mql2sql_app.ask(question, debug=True)

                print("\n" + "=" * 40)
                print("【回答】")
                print(result["answer"])

                if result.get("debug_info"):
                    print("\n【调试信息】")
                    if result["debug_info"].get("sql"):
                        print("生成的 SQL:")
                        print(result["debug_info"]["sql"])

            except KeyboardInterrupt:
                print("\n再见！")
                break
            except Exception as e:
                print(f"错误: {e}")


if __name__ == "__main__":
    main()
