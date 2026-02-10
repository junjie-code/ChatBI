# ============================================================
# app/agent/answer_agent.py
# LLM 结果解读 Agent — 将查询结果转为自然语言回答
#
# 功能说明:
# 这个模块负责将结构化的查询结果转换为用户友好的自然语言回答。
# 它是整个问答流程的最后一环，直接影响用户体验。
#
# 设计原则:
# 1. 直接回答用户问题，突出关键数字
# 2. 解读数据趋势（涨跌、环比、同比）
# 3. 提供数据口径说明（透明化）
# 4. 不编造数据，只基于查询结果回答
# ============================================================

import json
from typing import Dict, List, Optional, Any
from dataclasses import dataclass


@dataclass
class AnswerResult:
    """
    回答结果数据结构

    包含:
    - answer: 自然语言回答
    - data_table: 原始数据表格
    - explanation: 可解释性信息
    """
    answer: str                    # 自然语言回答
    data_table: Dict              # 原始查询结果
    explanation: Dict             # 可解释性信息（指标口径、数据血缘等）
    confidence: float = 1.0       # 回答置信度


class AnswerAgent:
    """
    LLM 结果解读 Agent

    主要职责:
    1. 接收查询结果和指标定义
    2. 调用 LLM 生成自然语言回答
    3. 附加可解释性信息

    输出格式:
    - 自然语言回答（直接回答用户问题）
    - 数据表格（原始数据）
    - 可解释性信息（指标口径、SQL、数据血缘）
    """

    # System Prompt: 引导 LLM 生成高质量的数据解读
    SYSTEM_PROMPT = """
你是一个专业的数据分析助手。根据以下查询结果和指标定义，用清晰的业务语言回答用户的问题。

要求：
1. 直接回答用户的问题，突出关键数字
2. 数字使用合适的单位（如"万元"、"亿元"），保留适当的小数位
3. 如有环比/同比数据，解读涨跌趋势（如"环比增长5.3%"、"同比下降2.1%"）
4. 如有多条数据，可以做简单的对比分析
5. 末尾用【数据口径】标注数据的业务定义
6. 不要编造数据，只基于查询结果回答
7. 回答要简洁专业，避免冗余

示例回答格式：
"桂林门店2024年9月销售额为120万元，月环比增长5.3%，年同比增长12.1%。
【数据口径】销售额为含税销售额，不含退款和消费券抵扣金额。"
"""

    def __init__(self, llm_client):
        """
        初始化结果解读 Agent

        参数:
            llm_client: LLM 客户端，用于调用大语言模型
        """
        self.llm = llm_client

    def generate_answer(self, user_question: str, query_result: Dict,
                       explanation: Dict) -> AnswerResult:
        """
        生成自然语言回答

        参数:
            user_question: 用户的原始问题
            query_result: SQL 执行结果
                {
                    "columns": ["门店", "销售额", "月环比"],
                    "rows": [["桂林", 1200000, 5.3], ...],
                    "row_count": 2,
                    "execution_time_ms": 156
                }
            explanation: 可解释性信息
                {
                    "metrics_used": [...],
                    "sql_used": "SELECT ...",
                    "lineage": {...}
                }

        返回:
            AnswerResult 对象
        """
        # 构建上下文信息
        context = self._build_context(user_question, query_result, explanation)

        # 调用 LLM 生成回答
        answer = self.llm.chat(
            system=self.SYSTEM_PROMPT,
            user=context
        )

        # 构建返回结果
        return AnswerResult(
            answer=answer,
            data_table=query_result,
            explanation=explanation,
            confidence=1.0
        )

    def _build_context(self, user_question: str, query_result: Dict,
                      explanation: Dict) -> str:
        """
        构建 LLM 上下文

        将查询结果和指标定义格式化为 LLM 可理解的文本。
        """
        # 格式化查询结果为表格形式
        table_str = self._format_result_table(query_result)

        # 格式化指标口径
        metrics_desc = self._format_metrics_description(explanation)

        context = f"""
用户问题: {user_question}

查询结果:
{table_str}

指标口径:
{metrics_desc}

请根据以上信息，用自然语言回答用户的问题。
"""
        return context

    def _format_result_table(self, query_result: Dict) -> str:
        """
        将查询结果格式化为表格字符串

        示例输出:
        | 门店 | 销售额 | 月环比 |
        |------|--------|--------|
        | 桂林 | 1200000 | 5.3 |
        """
        columns = query_result.get("columns", [])
        rows = query_result.get("rows", [])

        if not columns or not rows:
            return "无数据"

        # 构建表头
        header = "| " + " | ".join(str(c) for c in columns) + " |"
        separator = "|" + "|".join(["------" for _ in columns]) + "|"

        # 构建数据行
        data_rows = []
        for row in rows:
            row_str = "| " + " | ".join(str(v) for v in row) + " |"
            data_rows.append(row_str)

        return "\n".join([header, separator] + data_rows)

    def _format_metrics_description(self, explanation: Dict) -> str:
        """
        格式化指标口径描述
        """
        metrics_used = explanation.get("metrics_used", [])

        if not metrics_used:
            return "无指标定义信息"

        lines = []
        for metric in metrics_used:
            name = metric.get("name", "未知")
            definition = metric.get("definition", "无定义")
            expression = metric.get("expression", "")

            line = f"- {name}: {definition}"
            if expression:
                line += f" (计算公式: {expression})"
            lines.append(line)

        return "\n".join(lines)

    def generate_simple_answer(self, query_result: Dict) -> str:
        """
        生成简单的回答（不使用 LLM）

        当 LLM 不可用或需要快速响应时，使用规则生成简单回答。
        """
        columns = query_result.get("columns", [])
        rows = query_result.get("rows", [])

        if not rows:
            return "查询无结果"

        if len(rows) == 1:
            # 单行结果
            row = rows[0]
            parts = []
            for i, col in enumerate(columns):
                value = row[i]
                # 格式化数值
                if isinstance(value, (int, float)):
                    if abs(value) >= 10000:
                        value = f"{value/10000:.2f}万"
                    elif isinstance(value, float):
                        value = f"{value:.2f}"
                parts.append(f"{col}: {value}")
            return "，".join(parts)
        else:
            # 多行结果
            return f"共查询到 {len(rows)} 条数据"


class MockAnswerLLM:
    """
    模拟 LLM 客户端，用于测试

    使用模板生成回答，不依赖真实的 LLM API。
    """

    def chat(self, system: str, user: str) -> str:
        """
        模拟 LLM 对话

        解析上下文中的数据，生成模板化的回答。
        """
        # 简单的模板回答
        # 实际应用中应该解析 user 中的数据
        return """根据查询结果，数据如下：

查询已完成，请查看上方数据表格了解详细信息。

【数据口径】以上数据来自数据仓库，具体口径请参考指标定义。"""


# ============================================================
# 使用示例
# ============================================================
if __name__ == "__main__":
    # 创建模拟 LLM 客户端
    llm_client = MockAnswerLLM()

    # 创建 Answer Agent
    agent = AnswerAgent(llm_client)

    # 模拟查询结果
    query_result = {
        "columns": ["门店", "销售额", "月环比", "年同比"],
        "rows": [
            ["桂林旗舰店", 1200000, 5.3, 12.1]
        ],
        "row_count": 1,
        "execution_time_ms": 156
    }

    # 模拟可解释性信息
    explanation = {
        "metrics_used": [
            {
                "name": "销售额",
                "definition": "含税销售额，不含退款和消费券抵扣金额",
                "expression": "SUM(order_amount)"
            }
        ],
        "sql_used": "SELECT store_name, SUM(order_amount) FROM ...",
        "lineage": {"upstream": "ods_order_raw"}
    }

    # 生成回答
    result = agent.generate_answer(
        user_question="桂林门店9月销售额及月环比、年同比",
        query_result=query_result,
        explanation=explanation
    )

    print("生成的回答:")
    print(result.answer)
    print("\n原始数据:")
    print(json.dumps(result.data_table, ensure_ascii=False, indent=2))
