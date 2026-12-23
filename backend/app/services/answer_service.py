import logging
import time
import re
from typing import List
from fastapi import HTTPException, status
from app.config import Settings
from app.services.retrieval_service import RetrievalService
from app.services.prompt_service import PromptService
from app.services.llm_service import LLMService
from app.models.response_models import AnswerResponse, AnswerSource

logger = logging.getLogger("app.services.answer_service")

GREETING_PATTERNS = {
    "hi", "hello", "hey", "hii", "helo", "good morning", "good afternoon",
    "good evening", "howdy", "greetings", "yo", "sup", "how are you",
    "how r u", "whats up", "what is up"
}
THANKS_PATTERNS = {"thanks", "thank you", "thx", "ty", "appreciate it", "thanks a lot"}
CAPABILITY_PATTERNS = [
    "what can you do", "how can you help", "who are you", "what are you",
    "what is your name", "whats your name", "your capabilities", "how do you work"
]
DOC_REFERENCE_PATTERNS = [
    "this document", "the document", "uploaded document", "uploaded file",
    "this file", "the file", "this pdf", "the pdf", "attached document",
    "in the document", "from the document", "summarize this", "summarize the",
    "these documents", "these pdfs", "all documents", "both documents",
    "compare", "medical report", "resume", "iron deficiency"
]


class AnswerService:
    """Service to coordinate the full RAG pipeline: retrieval, prompt building, LLM execution, and response validation."""

    def __init__(self, settings: Settings):
        self.settings = settings
        self.retrieval_service = RetrievalService(settings)
        self.prompt_service = PromptService()
        self.llm_service = LLMService(settings)

    @staticmethod
    def _classify_conversational_intent(question: str) -> str | None:
        """Detects greetings, thanks, or capability questions that do not need document retrieval."""
        q_clean = re.sub(r"[^\w\s]", "", question.lower()).strip()
        if not q_clean:
            return None
        words = q_clean.split()
        has_doc_ref = any(p in question.lower() for p in DOC_REFERENCE_PATTERNS)
        if not has_doc_ref:
            if q_clean in GREETING_PATTERNS:
                return "greeting"
            if len(words) <= 6 and words[0] in {"hi", "hello", "hey", "hii", "helo", "greetings", "howdy"}:
                return "greeting"
            if q_clean in THANKS_PATTERNS or (len(words) <= 6 and any(t in q_clean for t in ["thank you", "thanks"])):
                return "thanks"
            if any(p in q_clean for p in CAPABILITY_PATTERNS):
                return "capability"
        return None

    @staticmethod
    def _is_document_scoped_query(question: str) -> bool:
        from app.config import document_filter_context
        ctx = document_filter_context.get()
        if isinstance(ctx, dict) and ctx.get("scope") in ("single", "selected"):
            return True
        if isinstance(ctx, str) and ctx not in ("all", "None", ""):
            return True
        q_lower = question.lower()
        return any(p in q_lower for p in DOC_REFERENCE_PATTERNS)

    @staticmethod
    def _build_sources(chunks) -> List[AnswerSource]:
        seen = set()
        sources: List[AnswerSource] = []
        for chunk in chunks:
            key = (chunk.document_id, chunk.page_number, chunk.chunk_id)
            if key in seen:
                continue
            seen.add(key)
            excerpt = chunk.text[:160].strip() + ("..." if len(chunk.text) > 160 else "")
            sources.append(
                AnswerSource(
                    document_id=chunk.document_id,
                    document_name=chunk.document_name,
                    page_number=chunk.page_number,
                    chunk_id=chunk.chunk_id,
                    similarity_score=chunk.similarity_score,
                    excerpt=excerpt,
                )
            )
        return sources

    @staticmethod
    def _build_general_prompt(
        question: str,
        conversation_summary: str | None = None,
        recent_messages: List[dict] | None = None,
    ) -> str:
        history_lines = []
        if recent_messages:
            for msg in recent_messages[-6:]:
                role = "User" if msg["role"] == "user" else "Assistant"
                history_lines.append(f"{role}: {msg['content']}")
        history_str = "\n".join(history_lines) if history_lines else "No recent messages."
        summary_str = conversation_summary if conversation_summary else "No summary available."
        return (
            "SYSTEM: You are IntelChat, an intelligent AI knowledge assistant that supports natural general conversation, "
            "document understanding, multi-document comparison, summarization, and contextual question answering. "
            "Respond naturally, warmly, and concisely or in detail as appropriate. "
            "Do not force every reply to start with the same canned introduction. "
            "No uploaded document excerpts were used for this response, so do NOT claim or imply that this answer came from uploaded documents.\n\n"
            f"SUMMARY:\n{summary_str}\n\n"
            f"HISTORY:\n{history_str}\n\n"
            f"USER MESSAGE:\n{question}\n\n"
            "ANSWER:"
        )

    def validate_answer_keywords(self, answer: str, context_text: str, question: str = "") -> bool:
        """Extracts and verifies that generated answer keywords appear in the retrieved context or query."""
        # Only true grammatical/function stop words — do NOT include domain/topic words here.
        # Domain words (cloud, computing, features, etc.) must remain so the grounding check works.
        stop_words = {
            "what", "is", "are", "the", "a", "an", "of", "to", "in", "for", "with",
            "on", "at", "by", "about", "how", "why", "where", "who", "would",
            "should", "could", "from", "this", "that", "these", "those",
            "them", "then", "there", "they", "been", "have", "were", "will", "your",
            "cannot", "however", "under", "other", "thereby", "therefore",
            "here", "above", "below", "following", "also", "which", "their",
            "when", "than", "more", "some", "such", "into", "over", "after"
        }
        
        # Extract words of 4+ characters
        answer_words = set(re.findall(r'\b[a-zA-Z]{4,}\b', answer.lower()))
        answer_keywords = {w for w in answer_words if w not in stop_words}
        
        context_words = set(re.findall(r'\b[a-zA-Z]{4,}\b', context_text.lower()))
        context_keywords = {w for w in context_words if w not in stop_words}
        
        question_words = set(re.findall(r'\b[a-zA-Z]{4,}\b', question.lower()))
        question_keywords = {w for w in question_words if w not in stop_words}
        
        # Combined allowed keywords from context and the question itself
        allowed_keywords = context_keywords.union(question_keywords)
        
        if not answer_keywords:
            return True  # Short answers/fallback or no keywords to validate
            
        matched_keywords = answer_keywords.intersection(allowed_keywords)
        match_ratio = len(matched_keywords) / len(answer_keywords)
        
        logger.info("Answer keywords check: Matched %d/%d (Ratio: %.2f) of generated keywords against allowed keywords.", 
                    len(matched_keywords), len(answer_keywords), match_ratio)
        
        # Require that at least 15% of answer's keywords exist in the allowed set.
        # LLMs rephrase and synthesize — a strict threshold incorrectly discards valid grounded answers.
        if match_ratio < 0.15:
            logger.warning("Answer validation failed: generated words fail grounding threshold. Unmatched words: %s", 
                           answer_keywords - allowed_keywords)
            return False
            
        return True

    def validate_answer(self, answer: str, context_text: str, question: str = "") -> bool:
        """Runs validation checks on LLM generated answers to ensure grounding and formatting health."""
        if not answer or not answer.strip():
            logger.warning("Answer validation failed: Empty or whitespace response.")
            return False
            
        fallback_msg = "I couldn't find sufficient information in the uploaded documents to answer this question."
        if answer.strip().lower() == fallback_msg.lower():
            return True
            
        # 1. Check for duplicate paragraphs
        paragraphs = [p.strip() for p in answer.split("\n\n") if p.strip()]
        seen_paragraphs = set()
        for p in paragraphs:
            if p.lower() in seen_paragraphs:
                logger.warning("Answer validation failed: Repeated paragraph detected.")
                return False
            seen_paragraphs.add(p.lower())
            
        # 2. Check for duplicate sentences
        for p in paragraphs:
            sentences = re.split(r'(?<=[.!?])\s+', p)
            seen_sentences = set()
            for s in sentences:
                s_clean = s.strip()
                if not s_clean:
                    continue
                if s_clean.lower() in seen_sentences:
                    logger.warning("Answer validation failed: Repeated sentence detected: '%s'", s_clean[:50])
                    return False
                seen_sentences.add(s_clean.lower())
                
        # 3. Check for grounded keywords mapping to context
        if not self.validate_answer_keywords(answer, context_text, question):
            return False
            
        return True

    async def generate_grounded_answer(
        self, 
        question: str,
        rewritten_query: str | None = None,
        conversation_summary: str | None = None,
        recent_messages: List[dict] | None = None
    ) -> AnswerResponse:
        """Coordinates RAG pipeline to generate grounded answer for user question.
        
        Args:
            question: The user's original question query.
            rewritten_query: Optional standalone rewritten question for retrieval.
            conversation_summary: Optional conversation summary.
            recent_messages: Optional list of recent messages.
            
        Returns:
            AnswerResponse detailing success status, original query, generated answer,
            retrieval confidence, sources, and total pipeline response time.
        """
        start_time = time.time()
        fallback_msg = "I couldn't find sufficient information in the uploaded documents to answer this question."
        logger.info("RAG chat pipeline started for question: '%s'", question)

        # 0. Route greetings, thanks, capability queries, or scope='none' directly to Groq (no hardcoded replies)
        from app.config import document_filter_context
        ctx = document_filter_context.get()
        is_none_scope = isinstance(ctx, dict) and ctx.get("scope") == "none"
        conv_intent = self._classify_conversational_intent(question)
        if conv_intent or is_none_scope:
            general_prompt = self._build_general_prompt(question, conversation_summary, recent_messages)
            answer, _ = await self.llm_service.generate_response_with_usage(general_prompt)
            return AnswerResponse(
                success=True,
                question=question,
                answer=answer,
                retrieval_confidence="HIGH",
                sources=[],
                response_time=round(time.time() - start_time, 4),
            )

        query_for_retrieval = rewritten_query if rewritten_query else question

        # 1. Retrieval
        retrieval_start = time.time()
        try:
            retrieval_resp = await self.retrieval_service.retrieve_relevant_chunks(query_for_retrieval)
            retrieval_time = time.time() - retrieval_start
            logger.info("Retrieval phase complete using query: '%s'. Found %d sources. Confidence: %s. Retrieval Time: %.4fs", 
                        query_for_retrieval, len(retrieval_resp.results), retrieval_resp.retrieval_confidence, retrieval_time)
        except HTTPException as e:
            if e.status_code == status.HTTP_404_NOT_FOUND:
                if not self._is_document_scoped_query(question):
                    general_prompt = self._build_general_prompt(question, conversation_summary, recent_messages)
                    answer, _ = await self.llm_service.generate_response_with_usage(general_prompt)
                    return AnswerResponse(
                        success=True,
                        question=question,
                        answer=answer,
                        retrieval_confidence="LOW",
                        sources=[],
                        response_time=round(time.time() - start_time, 4),
                    )
                logger.warning("No documents retrieved for question: '%s'", question)
                elapsed = round(time.time() - start_time, 4)
                return AnswerResponse(
                    success=True,
                    question=question,
                    answer=fallback_msg,
                    retrieval_confidence="LOW",
                    sources=[],
                    response_time=elapsed
                )
            raise e
        except Exception as e:
            logger.exception("Unexpected failure during retrieval phase of RAG pipeline.")
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Retrieval phase failed: {str(e)}"
            )

        if not retrieval_resp.results:
            elapsed = round(time.time() - start_time, 4)
            return AnswerResponse(
                success=True,
                question=question,
                answer=fallback_msg,
                retrieval_confidence="LOW",
                sources=[],
                response_time=elapsed
            )

        # 2. Multi-factor Confidence/Weak Retrieval Check
        highest_score = retrieval_resp.results[0].similarity_score if retrieval_resp.results else 0.0
        is_weak_confidence = retrieval_resp.retrieval_confidence == "LOW"
        is_weak_similarity = highest_score < 0.25
        is_few_sources = len(retrieval_resp.results) <= 1

        is_weak_retrieval = is_weak_confidence and is_weak_similarity and is_few_sources
        
        if is_weak_retrieval:
            logger.info("Multi-factor check determined weak retrieval (Confidence: %s, Max similarity: %.3f, Source count: %d). Returning fallback response.",
                        retrieval_resp.retrieval_confidence, highest_score, len(retrieval_resp.results))
            elapsed = round(time.time() - start_time, 4)
            return AnswerResponse(
                success=True,
                question=question,
                answer=fallback_msg,
                retrieval_confidence=retrieval_resp.retrieval_confidence,
                sources=[
                    AnswerSource(
                        document_name=chunk.document_name,
                        page_number=chunk.page_number,
                        chunk_id=chunk.chunk_id,
                        similarity_score=chunk.similarity_score
                    )
                    for chunk in retrieval_resp.results
                ],
                response_time=elapsed
            )

        # 3. Prompt Builder
        prompt_build_start = time.time()
        try:
            prompt, question_type, context_char_len = self.prompt_service.build_grounded_prompt(
                question, retrieval_resp.results, conversation_summary, recent_messages
            )
            prompt_build_time = time.time() - prompt_build_start
        except Exception as e:
            logger.exception("Failed to build prompt.")
            if isinstance(e, HTTPException):
                raise e
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Prompt builder failed: {str(e)}"
            )

        # 4. LLM execution
        llm_start = time.time()
        try:
            answer, usage = await self.llm_service.generate_response_with_usage(prompt)
            llm_time = time.time() - llm_start
        except Exception as e:
            logger.exception("Failed to generate answer from LLM.")
            if isinstance(e, HTTPException):
                raise e
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"LLM execution failed: {str(e)}"
            )

        # Combine source texts for keyword verification
        combined_context_text = " ".join([c.text for c in retrieval_resp.results])

        # 5. Answer Validation Check
        if "information notice" in answer.lower() and "quota exceeded" in answer.lower():
            is_answer_valid = True
        else:
            is_answer_valid = self.validate_answer(answer, combined_context_text, question)
        
        # If the LLM returned a partial fallback or validation check failed, force standard fallback
        if "couldn't find sufficient information" in answer.lower() or not is_answer_valid:
            logger.warning("Generated answer failed validation or matches fallback text. Overriding with standard fallback.")
            answer = fallback_msg

        # 6. Final Response and Deduplicated Source Attribution
        sources = self._build_sources(retrieval_resp.results)
        
        elapsed_time = round(time.time() - start_time, 4)
        
        # Log Pipeline Metrics concisely
        logger.info(
            "RAG Pipeline execution metrics:\n"
            "  Question Type: %s\n"
            "  Prompt Length: %d characters\n"
            "  Context Length: %d characters\n"
            "  Retrieved Source Count: %d\n"
            "  LLM Response Time: %.4f seconds\n"
            "  Generated Answer Length: %d characters\n"
            "  Total Pipeline Time: %.4f seconds",
            question_type,
            len(prompt),
            context_char_len,
            len(sources),
            llm_time,
            len(answer),
            elapsed_time
        )

        # Record conversation quality metrics
        is_fallback = answer == fallback_msg
        from app.services.conversation_service import ConversationService
        ConversationService.record_pipeline_metrics(
            prompt_chars=len(prompt),
            context_chars=context_char_len,
            source_count=len(sources),
            is_fallback=is_fallback
        )
        
        return AnswerResponse(
            success=True,
            question=question,
            answer=answer,
            retrieval_confidence=retrieval_resp.retrieval_confidence,
            sources=sources,
            response_time=elapsed_time
        )

    async def stream_grounded_answer(
        self,
        question: str,
        rewritten_query: str | None = None,
        conversation_summary: str | None = None,
        recent_messages: List[dict] | None = None,
    ):
        """Asynchronous generator that retrieves context, streams LLM deltas, and validates the final answer."""
        start_time = time.time()
        fallback_msg = "I couldn't find sufficient information in the uploaded documents to answer this question."
        query_for_retrieval = rewritten_query if rewritten_query else question

        # 0. Route greetings, thanks, capability queries, or scope='none' directly to Groq SSE (no hardcoded replies)
        from app.config import document_filter_context
        ctx = document_filter_context.get()
        is_none_scope = isinstance(ctx, dict) and ctx.get("scope") == "none"
        conv_intent = self._classify_conversational_intent(question)
        if conv_intent or is_none_scope:
            general_prompt = self._build_general_prompt(question, conversation_summary, recent_messages)
            yield {
                "type": "metadata",
                "retrieval_confidence": "HIGH",
                "sources": [],
                "retrieval_time": 0.0,
            }
            conv_chunks: List[str] = []
            ttft_conv: float | None = None
            p_tok_c, c_tok_c = 0, 0
            try:
                async for ev in self.llm_service.stream_response(general_prompt):
                    if ev["type"] == "delta":
                        if ttft_conv is None:
                            ttft_conv = round(time.time() - start_time, 4)
                        conv_chunks.append(ev["content"])
                        yield {"type": "delta", "content": ev["content"]}
                    elif ev["type"] == "usage":
                        p_tok_c = ev.get("prompt_tokens", 0)
                        c_tok_c = ev.get("completion_tokens", 0)
            except HTTPException as llm_err:
                yield {"type": "error", "status_code": llm_err.status_code, "message": str(llm_err.detail)}
                return
            except Exception:
                yield {"type": "error", "status_code": 502, "message": "Streaming interrupted due to provider error."}
                return
            final_conv = "".join(conv_chunks).strip() or "Hello! How can I help you today?"
            elapsed_conv = round(time.time() - start_time, 4)
            yield {
                "type": "done",
                "answer": final_conv,
                "validated": True,
                "replaced": False,
                "retrieval_confidence": "HIGH",
                "sources": [],
                "response_time": elapsed_conv,
                "ttft": ttft_conv if ttft_conv is not None else elapsed_conv,
                "prompt_tokens": p_tok_c,
                "completion_tokens": c_tok_c,
            }
            return

        # 1. Retrieval
        retrieval_start = time.time()
        try:
            retrieval_resp = await self.retrieval_service.retrieve_relevant_chunks(query_for_retrieval)
            retrieval_time = round(time.time() - retrieval_start, 4)
        except HTTPException as e:
            if e.status_code == status.HTTP_404_NOT_FOUND:
                if not self._is_document_scoped_query(question):
                    general_prompt = self._build_general_prompt(question, conversation_summary, recent_messages)
                    yield {
                        "type": "metadata",
                        "retrieval_confidence": "LOW",
                        "sources": [],
                        "retrieval_time": round(time.time() - retrieval_start, 4),
                    }
                    chunks_out: List[str] = []
                    ttft_gen: float | None = None
                    p_tok, c_tok = 0, 0
                    try:
                        async for ev in self.llm_service.stream_response(general_prompt):
                            if ev["type"] == "delta":
                                if ttft_gen is None:
                                    ttft_gen = round(time.time() - start_time, 4)
                                chunks_out.append(ev["content"])
                                yield {"type": "delta", "content": ev["content"]}
                            elif ev["type"] == "usage":
                                p_tok = ev.get("prompt_tokens", 0)
                                c_tok = ev.get("completion_tokens", 0)
                    except HTTPException as llm_err:
                        yield {"type": "error", "status_code": llm_err.status_code, "message": str(llm_err.detail)}
                        return
                    except Exception:
                        yield {"type": "error", "status_code": 502, "message": "Streaming interrupted due to provider error."}
                        return
                    final_gen = "".join(chunks_out).strip() or fallback_msg
                    elapsed_gen = round(time.time() - start_time, 4)
                    yield {
                        "type": "done",
                        "answer": final_gen,
                        "validated": True,
                        "replaced": False,
                        "retrieval_confidence": "LOW",
                        "sources": [],
                        "response_time": elapsed_gen,
                        "ttft": ttft_gen if ttft_gen is not None else elapsed_gen,
                        "prompt_tokens": p_tok,
                        "completion_tokens": c_tok,
                    }
                    return
                elapsed = round(time.time() - start_time, 4)
                yield {
                    "type": "metadata",
                    "retrieval_confidence": "LOW",
                    "sources": [],
                    "retrieval_time": round(time.time() - retrieval_start, 4),
                }
                yield {"type": "delta", "content": fallback_msg}
                yield {
                    "type": "done",
                    "answer": fallback_msg,
                    "validated": True,
                    "replaced": False,
                    "retrieval_confidence": "LOW",
                    "sources": [],
                    "response_time": elapsed,
                    "ttft": elapsed,
                    "prompt_tokens": 0,
                    "completion_tokens": 0,
                }
                return
            yield {"type": "error", "status_code": e.status_code, "message": str(e.detail)}
            return
        except Exception as e:
            logger.exception("Unexpected failure during retrieval phase of streaming RAG pipeline.")
            yield {"type": "error", "status_code": 500, "message": f"Retrieval phase failed: {str(e)}"}
            return

        sources = [s.model_dump() for s in self._build_sources(retrieval_resp.results)]

        highest_score = retrieval_resp.results[0].similarity_score if retrieval_resp.results else 0.0
        is_weak_retrieval = (
            not retrieval_resp.results
            or (
                retrieval_resp.retrieval_confidence == "LOW"
                and highest_score < 0.25
                and len(retrieval_resp.results) <= 1
            )
        )

        if is_weak_retrieval:
            elapsed = round(time.time() - start_time, 4)
            yield {
                "type": "metadata",
                "retrieval_confidence": retrieval_resp.retrieval_confidence,
                "sources": sources,
                "retrieval_time": retrieval_time,
            }
            yield {"type": "delta", "content": fallback_msg}
            yield {
                "type": "done",
                "answer": fallback_msg,
                "validated": True,
                "replaced": False,
                "retrieval_confidence": retrieval_resp.retrieval_confidence,
                "sources": sources,
                "response_time": elapsed,
                "ttft": elapsed,
                "prompt_tokens": 0,
                "completion_tokens": 0,
            }
            return

        # 2. Prompt Construction
        try:
            prompt, question_type, context_char_len = self.prompt_service.build_grounded_prompt(
                question, retrieval_resp.results, conversation_summary, recent_messages
            )
        except HTTPException as e:
            yield {"type": "error", "status_code": e.status_code, "message": str(e.detail)}
            return
        except Exception as e:
            yield {"type": "error", "status_code": 500, "message": f"Prompt builder failed: {str(e)}"}
            return

        # 3. Emit retrieval metadata before streaming tokens
        yield {
            "type": "metadata",
            "retrieval_confidence": retrieval_resp.retrieval_confidence,
            "sources": sources,
            "retrieval_time": retrieval_time,
        }

        # 4. Stream tokens from AsyncGroq
        streamed_chunks: List[str] = []
        ttft: float | None = None
        prompt_tokens = 0
        completion_tokens = 0

        try:
            async for event in self.llm_service.stream_response(prompt):
                if event["type"] == "delta":
                    if ttft is None:
                        ttft = round(time.time() - start_time, 4)
                    streamed_chunks.append(event["content"])
                    yield {"type": "delta", "content": event["content"]}
                elif event["type"] == "usage":
                    prompt_tokens = event.get("prompt_tokens", 0)
                    completion_tokens = event.get("completion_tokens", 0)
        except HTTPException as e:
            yield {"type": "error", "status_code": e.status_code, "message": str(e.detail)}
            return
        except Exception:
            logger.exception("Unexpected error during streaming LLM generation.")
            yield {"type": "error", "status_code": 502, "message": "Streaming interrupted due to provider error."}
            return

        raw_answer = "".join(streamed_chunks).strip()
        combined_context_text = " ".join([c.text for c in retrieval_resp.results])

        # 5. Grounding Validation (distinguish provisional streamed content from validated answer)
        is_valid = bool(raw_answer) and self.validate_answer(raw_answer, combined_context_text, question)
        replaced = False
        final_answer = raw_answer

        if not raw_answer or "couldn't find sufficient information" in raw_answer.lower() or not is_valid:
            if raw_answer and raw_answer.lower() != fallback_msg.lower():
                replaced = True
                logger.warning("Streamed answer failed grounding validation; replacing with standard fallback.")
            final_answer = fallback_msg

        elapsed_time = round(time.time() - start_time, 4)

        from app.services.conversation_service import ConversationService
        ConversationService.record_pipeline_metrics(
            prompt_chars=len(prompt),
            context_chars=context_char_len,
            source_count=len(sources),
            is_fallback=(final_answer == fallback_msg),
        )

        logger.info(
            "Streaming RAG Complete - Question Type: %s, TTFT: %ss, Total: %.4fs, Prompt Tokens: %d, Completion Tokens: %d",
            question_type,
            ttft,
            elapsed_time,
            prompt_tokens,
            completion_tokens,
        )

        yield {
            "type": "done",
            "answer": final_answer,
            "validated": is_valid,
            "replaced": replaced,
            "retrieval_confidence": retrieval_resp.retrieval_confidence,
            "sources": sources,
            "response_time": elapsed_time,
            "ttft": ttft if ttft is not None else elapsed_time,
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
        }

