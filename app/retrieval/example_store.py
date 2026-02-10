# ============================================================
# app/retrieval/example_store.py
# 动态 Few-shot 示例检索器
#
# 功能说明:
# 这个模块负责管理和检索 Few-shot 示例。Few-shot learning 是一种让
# 大语言模型通过少量示例来学习任务模式的技术。
#
# 核心思想:
# 维护一个 (自然语言问题, MQL/SQL, 难度标签) 三元组语料库。
# 当用户提问时，通过向量相似度检索最相关的示例，注入到 prompt 中，
# 让 LLM "看到" 与当前问题结构最接近的解析模式。
#
# 为什么使用动态检索而非静态 few-shot:
# 1. 静态 few-shot 示例固定，无法覆盖所有问题类型
# 2. 动态检索能根据问题语义找到最相关的示例
# 3. 对复杂模式（JOIN、同环比等）效果显著提升
# ============================================================

import json
import os
from typing import List, Dict, Optional, Any
from dataclasses import dataclass

# ChromaDB 是一个开源的向量数据库，用于存储和检索向量化的文本
# 它支持持久化存储，适合生产环境使用
try:
    import chromadb
    from chromadb.utils import embedding_functions
    CHROMADB_AVAILABLE = True
except ImportError:
    CHROMADB_AVAILABLE = False
    print("警告: chromadb 未安装，将使用模拟模式")


@dataclass
class ExampleItem:
    """
    单个 Few-shot 示例的数据结构

    属性说明:
    - question: 用户的自然语言问题，如 "桂林门店9月销售额"
    - mql: 结构化的 MQL 查询对象（Metric Query Language）
    - sql: 对应的 SQL 语句（可选，用于传统 NL2SQL 场景）
    - difficulty: 难度标签，用于分层检索
    - pattern_tags: 模式标签，描述 SQL 的结构特征
    - similarity_score: 与查询问题的相似度分数
    """
    question: str
    mql: Optional[Dict] = None
    sql: Optional[str] = None
    difficulty: str = "medium"
    pattern_tags: List[str] = None
    similarity_score: float = 0.0


class ExampleStore:
    """
    基于 ChromaDB 的动态 Few-shot 示例库

    主要功能:
    1. 加载和存储 Few-shot 示例
    2. 根据用户问题检索最相似的示例
    3. 支持按难度过滤
    4. 支持线上回流示例的添加

    使用流程:
    1. 初始化时加载种子示例到 ChromaDB
    2. 用户提问时，调用 retrieve() 检索相似示例
    3. 将检索结果格式化后注入 LLM prompt
    """

    def __init__(self, config: Dict[str, Any]):
        """
        初始化示例库

        参数:
            config: 配置字典，包含以下字段:
                - chroma_db_path: ChromaDB 持久化路径
                - embedding_model: Embedding 模型名称
                - collection_name: Collection 名称

        初始化步骤:
        1. 创建 ChromaDB 客户端（持久化模式）
        2. 加载 Embedding 模型
        3. 获取或创建 Collection
        """
        self.config = config

        # 从配置中提取参数
        self.chroma_db_path = config.get('chroma_db_path', './data/chroma_db')
        self.embedding_model = config.get('embedding_model', 'BAAI/bge-large-zh-v1.5')
        self.collection_name = config.get('collection_name', 'nl2mql_examples')

        if CHROMADB_AVAILABLE:
            # 初始化 ChromaDB 客户端
            # PersistentClient 会将数据持久化到磁盘，重启后数据不丢失
            self.client = chromadb.PersistentClient(path=self.chroma_db_path)

            # 初始化 Embedding 函数
            # SentenceTransformerEmbeddingFunction 使用 sentence-transformers 库
            # 将文本转换为向量表示
            try:
                self.embedding_fn = embedding_functions.SentenceTransformerEmbeddingFunction(
                    model_name=self.embedding_model
                )
            except Exception as e:
                print(f"警告: 无法加载 embedding 模型 {self.embedding_model}，使用默认模型")
                self.embedding_fn = embedding_functions.DefaultEmbeddingFunction()

            # 获取或创建 Collection
            # Collection 类似于数据库中的表，存储向量和元数据
            # hnsw:space 指定相似度计算方式，cosine 是余弦相似度
            self.collection = self.client.get_or_create_collection(
                name=self.collection_name,
                embedding_function=self.embedding_fn,
                metadata={"hnsw:space": "cosine"}
            )
        else:
            # 模拟模式：不使用 ChromaDB，仅用于测试
            self.client = None
            self.collection = None
            self._mock_examples = []

    def load_seed_examples(self, seed_file_path: str) -> int:
        """
        从 JSON 文件批量加载种子示例到 ChromaDB

        参数:
            seed_file_path: 种子示例 JSON 文件路径

        返回:
            加载的示例数量

        说明:
        - 这是幂等操作，使用 upsert 而非 insert
        - 已存在的示例会被更新，不会重复添加
        - 示例 ID 格式: seed_0001, seed_0002, ...
        """
        # 读取 JSON 文件
        if not os.path.exists(seed_file_path):
            raise FileNotFoundError(f"种子示例文件不存在: {seed_file_path}")

        with open(seed_file_path, 'r', encoding='utf-8') as f:
            examples = json.load(f)

        if not CHROMADB_AVAILABLE:
            # 模拟模式
            self._mock_examples = examples
            return len(examples)

        # 准备批量插入的数据
        ids = []           # 示例 ID 列表
        documents = []     # 文本内容列表（用于 embedding）
        metadatas = []     # 元数据列表

        for i, ex in enumerate(examples):
            # 生成唯一 ID，格式: seed_0001
            example_id = f"seed_{i:04d}"
            ids.append(example_id)

            # question 作为被 embed 的文本
            # ChromaDB 会自动调用 embedding_fn 将文本转为向量
            documents.append(ex["question"])

            # 元数据存储其他信息
            # 注意: ChromaDB 的元数据值必须是字符串、整数或浮点数
            metadatas.append({
                "mql": json.dumps(ex.get("mql", {}), ensure_ascii=False),
                "sql": ex.get("sql", ""),
                "difficulty": ex.get("difficulty", "medium"),
                "pattern_tags": ",".join(ex.get("pattern_tags", [])),
                "source": "seed"  # 标记来源为种子数据
            })

        # 使用 upsert 批量插入/更新
        # upsert = update + insert，存在则更新，不存在则插入
        self.collection.upsert(
            ids=ids,
            documents=documents,
            metadatas=metadatas
        )

        return len(examples)

    def retrieve(self, user_question: str, top_k: int = 5,
                 difficulty_filter: Optional[str] = None) -> List[ExampleItem]:
        """
        根据用户问题检索最相似的 Top-K 示例

        参数:
            user_question: 用户的自然语言问题
            top_k: 返回的示例数量，默认 5
            difficulty_filter: 可选的难度过滤条件 ("easy" / "medium" / "hard")

        返回:
            ExampleItem 列表，按相似度降序排列

        工作原理:
        1. 将 user_question 转换为向量（通过 embedding_fn）
        2. 在 ChromaDB 中进行向量相似度搜索
        3. 返回最相似的 top_k 个结果

        相似度计算:
        - 使用余弦相似度（cosine similarity）
        - ChromaDB 返回的是距离（distance），需要转换为相似度
        - similarity = 1 - distance
        """
        if not CHROMADB_AVAILABLE:
            # 模拟模式：简单的关键词匹配
            return self._mock_retrieve(user_question, top_k)

        # 构建过滤条件
        # ChromaDB 支持对元数据进行过滤
        where_filter = None
        if difficulty_filter:
            where_filter = {"difficulty": difficulty_filter}

        # 执行向量检索
        # query_texts: 查询文本，会自动转换为向量
        # n_results: 返回结果数量
        # where: 元数据过滤条件
        # include: 指定返回哪些字段
        results = self.collection.query(
            query_texts=[user_question],
            n_results=top_k,
            where=where_filter,
            include=["documents", "metadatas", "distances"]
        )

        # 组装返回结果
        examples = []

        # results 的结构: {"ids": [[...]], "documents": [[...]], ...}
        # 外层列表对应多个查询，这里只有一个查询，所以取 [0]
        for idx in range(len(results["ids"][0])):
            meta = results["metadatas"][0][idx]

            # 解析 MQL JSON
            mql_data = None
            if meta.get("mql"):
                try:
                    mql_data = json.loads(meta["mql"])
                except json.JSONDecodeError:
                    mql_data = None

            # 解析 pattern_tags
            tags = meta.get("pattern_tags", "").split(",") if meta.get("pattern_tags") else []

            # 计算相似度分数
            # ChromaDB 返回的是余弦距离，范围 [0, 2]
            # 相似度 = 1 - 距离，范围 [-1, 1]
            distance = results["distances"][0][idx]
            similarity = 1 - distance

            example = ExampleItem(
                question=results["documents"][0][idx],
                mql=mql_data,
                sql=meta.get("sql", ""),
                difficulty=meta.get("difficulty", "medium"),
                pattern_tags=tags,
                similarity_score=round(similarity, 4)
            )
            examples.append(example)

        return examples

    def _mock_retrieve(self, user_question: str, top_k: int) -> List[ExampleItem]:
        """
        模拟检索（当 ChromaDB 不可用时使用）
        使用简单的关键词匹配来模拟向量检索
        """
        scored_examples = []

        for ex in self._mock_examples:
            # 简单的关键词匹配计算相似度
            question = ex.get("question", "")
            common_chars = set(user_question) & set(question)
            score = len(common_chars) / max(len(set(user_question)), 1)

            scored_examples.append((ex, score))

        # 按分数排序
        scored_examples.sort(key=lambda x: x[1], reverse=True)

        # 返回 top_k 个结果
        results = []
        for ex, score in scored_examples[:top_k]:
            results.append(ExampleItem(
                question=ex.get("question", ""),
                mql=ex.get("mql"),
                sql=ex.get("sql", ""),
                difficulty=ex.get("difficulty", "medium"),
                pattern_tags=ex.get("pattern_tags", []),
                similarity_score=round(score, 4)
            ))

        return results

    def add_verified_example(self, question: str, mql: Dict, sql: str,
                            difficulty: str, tags: List[str]) -> str:
        """
        添加经人工校验的线上回流示例

        参数:
            question: 用户问题
            mql: MQL 查询对象
            sql: SQL 语句
            difficulty: 难度标签
            tags: 模式标签列表

        返回:
            新增示例的 ID

        说明:
        这是 L2 级别的语料扩充方式。当线上用户的问题被正确解析后，
        可以将其回流到示例库，不断丰富 Few-shot 示例。
        """
        if not CHROMADB_AVAILABLE:
            self._mock_examples.append({
                "question": question,
                "mql": mql,
                "sql": sql,
                "difficulty": difficulty,
                "pattern_tags": tags
            })
            return f"mock_{len(self._mock_examples)}"

        # 生成唯一 ID
        # 使用问题的哈希值作为 ID 的一部分，确保同一问题不会重复添加
        example_id = f"verified_{hash(question) & 0xFFFFFFFF:08x}"

        self.collection.upsert(
            ids=[example_id],
            documents=[question],
            metadatas=[{
                "mql": json.dumps(mql, ensure_ascii=False),
                "sql": sql,
                "difficulty": difficulty,
                "pattern_tags": ",".join(tags),
                "source": "online_verified"  # 标记来源为线上回流
            }]
        )

        return example_id

    def format_for_prompt(self, examples: List[ExampleItem]) -> str:
        """
        将检索到的示例格式化为可注入 LLM prompt 的文本

        参数:
            examples: ExampleItem 列表

        返回:
            格式化后的文本字符串

        格式示例:
        示例1:
          问题: 桂林门店9月销售额
          解析结果(MQL): {"metrics": ["销售额"], ...}

        示例2:
          问题: 各门店销售额占比
          解析结果(MQL): {"metrics": ["销售额"], "analysis": ["占比"]}
        """
        if not examples:
            return "暂无相关示例"

        prompt_parts = []

        for i, ex in enumerate(examples, 1):
            # 构建单个示例的文本
            part = f"示例{i}:\n"
            part += f"  问题: {ex.question}\n"

            # 如果有 MQL，展示 MQL
            if ex.mql:
                mql_str = json.dumps(ex.mql, ensure_ascii=False, indent=4)
                # 缩进处理，让输出更美观
                mql_str = mql_str.replace("\n", "\n    ")
                part += f"  解析结果(MQL): {mql_str}\n"

            # 如果有 SQL，也展示 SQL
            if ex.sql:
                part += f"  SQL: {ex.sql}\n"

            prompt_parts.append(part)

        return "\n".join(prompt_parts)

    def get_stats(self) -> Dict[str, Any]:
        """
        获取示例库的统计信息

        返回:
            包含统计信息的字典
        """
        if not CHROMADB_AVAILABLE:
            return {
                "total_count": len(self._mock_examples),
                "mode": "mock"
            }

        return {
            "total_count": self.collection.count(),
            "collection_name": self.collection_name,
            "mode": "chromadb"
        }


# ============================================================
# 命令行入口：用于初始化示例库
# 使用方法: python -m app.retrieval.example_store --init --seed data/examples/seed_examples.json
# ============================================================
if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Few-shot 示例库管理工具")
    parser.add_argument("--init", action="store_true", help="初始化示例库")
    parser.add_argument("--seed", type=str, help="种子示例文件路径")
    parser.add_argument("--stats", action="store_true", help="显示统计信息")

    args = parser.parse_args()

    # 默认配置
    config = {
        "chroma_db_path": "./data/chroma_db",
        "embedding_model": "BAAI/bge-large-zh-v1.5",
        "collection_name": "nl2mql_examples"
    }

    store = ExampleStore(config)

    if args.init and args.seed:
        count = store.load_seed_examples(args.seed)
        print(f"成功加载 {count} 个种子示例")

    if args.stats:
        stats = store.get_stats()
        print(f"示例库统计: {json.dumps(stats, ensure_ascii=False, indent=2)}")
