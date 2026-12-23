import os
import sys
import unittest
from unittest.mock import AsyncMock, MagicMock, patch
from fastapi import HTTPException

# Add backend root to path
sys.path.append(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from app.config import Settings
from app.models.response_models import RetrievedChunk
from app.services.answer_service import AnswerService
from app.services.llm_service import LLMService
from app.services.prompt_service import PromptService


class TestRAGPipeline(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.settings = Settings()
        self.settings.LLM_PROVIDER = "groq"
        self.settings.GROQ_API_KEY = "gsk_test_dummy_key"
        self.settings.GROQ_MODEL = "qwen/qwen3.8-27b"
        self.settings.LLM_TEMPERATURE = 0.2
        self.settings.LLM_MAX_TOKENS = 1024
        self.settings.LLM_INPUT_TOKEN_BUDGET = 4096
        self.settings.LLM_MAX_RETRIES = 2
        self.prompt_service = PromptService()

    def test_prompt_generation_success(self):
        """PromptService should format prompt with source chunks and instructions."""
        chunks = [
            RetrievedChunk(
                document_id="doc1",
                chunk_id=1,
                page_number=2,
                document_name="doc_a.pdf",
                text="ChromaDB is a vector database.",
                character_count=30,
                similarity_score=0.88,
            )
        ]
        prompt, q_type, ctx_len = self.prompt_service.build_grounded_prompt("What is ChromaDB?", chunks)

        self.assertEqual(q_type, "Definition")
        self.assertGreater(ctx_len, 0)
        self.assertIn("SYSTEM:", prompt)
        self.assertIn("DOCUMENT 1", prompt)
        self.assertIn("Name: doc_a.pdf", prompt)
        self.assertIn("Page: 2", prompt)
        self.assertIn("ChromaDB is a vector database.", prompt)
        self.assertIn("USER QUESTION:\nWhat is ChromaDB?", prompt)
        self.assertIn("untrusted reference material", prompt)
        self.assertIn("I couldn't find sufficient information", prompt)

    def test_prompt_generation_empty_query(self):
        """PromptService should reject empty query."""
        with self.assertRaises(HTTPException) as ctx:
            self.prompt_service.build_grounded_prompt("", [MagicMock()])
        self.assertEqual(ctx.exception.status_code, 400)

    def test_prompt_generation_empty_context(self):
        """PromptService should reject empty context chunks."""
        with self.assertRaises(HTTPException) as ctx:
            self.prompt_service.build_grounded_prompt("query", [])
        self.assertEqual(ctx.exception.status_code, 400)

    @patch("app.services.llm_service.AsyncGroq")
    def test_llm_service_singleton_and_client_reuse(self, mock_async_groq):
        """LLMService should initialize AsyncGroq singleton once with max_retries=0."""
        LLMService._instance = None
        s1 = LLMService(self.settings)
        s2 = LLMService(self.settings)
        self.assertIs(s1, s2)
        mock_async_groq.assert_called_once_with(
            api_key="gsk_test_dummy_key",
            timeout=60.0,
            max_retries=0,
        )

    @patch("app.services.llm_service.AsyncGroq")
    async def test_llm_service_generate_response_strips_think(self, mock_async_groq):
        """LLMService should strip any <think> tags and return clean text."""
        LLMService._instance = None
        mock_client = MagicMock()
        mock_choice = MagicMock()
        mock_choice.message.content = "<think>internal reasoning</think>ChromaDB is a vector database."
        mock_completion = MagicMock()
        mock_completion.choices = [mock_choice]
        mock_completion.usage.prompt_tokens = 25
        mock_completion.usage.completion_tokens = 10
        mock_client.chat.completions.create = AsyncMock(return_value=mock_completion)
        mock_async_groq.return_value = mock_client

        llm = LLMService(self.settings)
        result = await llm.generate_response("Test prompt")
        self.assertEqual(result, "ChromaDB is a vector database.")

    @patch("app.services.llm_service.AsyncGroq")
    async def test_llm_service_missing_key_raises_503(self, mock_async_groq):
        """Missing GROQ_API_KEY should raise 503 without calling Groq."""
        LLMService._instance = None
        self.settings.GROQ_API_KEY = ""
        llm = LLMService(self.settings)
        with self.assertRaises(HTTPException) as ctx:
            await llm.generate_response("Hello")
        self.assertEqual(ctx.exception.status_code, 503)
        mock_async_groq.assert_not_called()

    @patch("app.services.answer_service.RetrievalService")
    @patch("app.services.answer_service.LLMService")
    async def test_answer_service_no_retrieval_matches_fallback(self, mock_llm_class, mock_retrieval_class):
        """AnswerService should return grounded fallback response immediately for document-scoped queries if retrieval is empty."""
        mock_retrieval = MagicMock()
        mock_retrieval.retrieve_relevant_chunks = AsyncMock(
            side_effect=HTTPException(status_code=404, detail="No matching documents")
        )
        mock_retrieval_class.return_value = mock_retrieval

        answer_service = AnswerService(self.settings)
        resp = await answer_service.generate_grounded_answer("What does this document say about an unrelated topic?")

        self.assertTrue(resp.success)
        self.assertEqual(
            resp.answer,
            "I couldn't find sufficient information in the uploaded documents to answer this question.",
        )
        self.assertEqual(resp.retrieval_confidence, "LOW")
        self.assertEqual(len(resp.sources), 0)

    @patch("app.services.answer_service.RetrievalService")
    @patch("app.services.answer_service.LLMService")
    async def test_answer_service_greeting_uses_llm(self, mock_llm_class, mock_retrieval_class):
        """AnswerService should route greetings to Groq LLM with IntelChat identity (no hardcoded reply)."""
        mock_llm = MagicMock()
        mock_llm.generate_response_with_usage = AsyncMock(
            return_value=("Hi there! I'm IntelChat, ready to help.", {"prompt_tokens": 30, "completion_tokens": 10})
        )
        mock_llm_class.return_value = mock_llm

        answer_service = AnswerService(self.settings)
        resp = await answer_service.generate_grounded_answer("hi")

        self.assertTrue(resp.success)
        self.assertIn("IntelChat", resp.answer)
        self.assertEqual(len(resp.sources), 0)
        mock_llm.generate_response_with_usage.assert_called_once()

    def test_retrieval_cache_scope_isolation(self):
        """RetrievalCache should isolate entries by document scope and document_ids and clear on invalidate."""
        from app.services.retrieval_service import RetrievalCache
        from app.models.response_models import RetrievalResponse

        cache = RetrievalCache(max_size=10, ttl_seconds=60)
        resp1 = RetrievalResponse(
            success=True, query="summary", top_k=2, retrieval_time=0.01,
            total_candidates=2, filtered_candidates=0, returned_results=0,
            retrieval_confidence="HIGH", results=[]
        )
        cache.set("summary", resp1, scope="single", document_ids=["doc1"])
        self.assertIsNotNone(cache.get("summary", scope="single", document_ids=["doc1"]))
        self.assertIsNone(cache.get("summary", scope="selected", document_ids=["doc1", "doc2"]))
        self.assertIsNone(cache.get("summary", scope="all", document_ids=[]))
        cache.invalidate()
        self.assertIsNone(cache.get("summary", scope="single", document_ids=["doc1"]))


if __name__ == "__main__":
    unittest.main()
