# IntelChat

IntelChat is an AI-powered RAG (Retrieval-Augmented Generation) knowledge assistant that lets users upload PDF documents and ask questions using **Groq Cloud API** (`qwen/qwen3.8-27b`). It retrieves relevant document chunks via semantic search and streams accurate, context-aware answers in real time.

## Features

- **PDF Upload & Indexing**: Extract text with PyMuPDF, chunk with LangChain Text Splitters, and embed locally with Sentence Transformers.
- **Groq Cloud LLM Inference**: Powered by `qwen/qwen3.8-27b` via the official `AsyncGroq` SDK—no local LLM weights or Ollama required.
- **True Real-Time Streaming**: Server-Sent Events (SSE) via `POST /api/chat/stream` with `ReadableStream` progressive rendering and `AbortController` cancellation.
- **Optimized RAG Pipeline**: Adaptive Top-K retrieval, weighted ranking, diversity filtering, sentence-level compression, and TTL LRU retrieval caching.
- **Multi-Turn Conversation Memory**: Persistent SQLite storage with FTS5 full-text search, local title generation, and token-budget-aware history trimming.
- **Rate-Limit & Quota Protection**: Per-client sliding-window rate limiting, shared provider RPM/TPM pacing, and bounded exponential-backoff retries.
- **Responsive UI**: Dark/Light theme, pinned conversations, document filtering, and statistics dashboard.

## Tech Stack

**Frontend**
- Next.js 16 (React 19, TypeScript)
- Tailwind CSS v4
- Zustand & TanStack Query

**Backend**
- FastAPI & Uvicorn (Python 3.11+)
- Groq Python SDK (`groq` / `AsyncGroq`)
- ChromaDB (Vector Database)
- Sentence Transformers (`all-MiniLM-L6-v2`)
- PyMuPDF & `langchain-text-splitters`
- SQLite (Document Registry, Sessions, Messages, FTS5)

## System Architecture

```text
Next.js Frontend (Vercel)
   │  POST /api/chat/stream (Fetch + ReadableStream SSE)
   ▼
FastAPI Backend (Render / Cloud Container)
   ├─► RetrievalService ──► SentenceTransformers + ChromaDB
   ├─► PromptService    ──► Token-budgeted RAG prompt (4,096 input budget)
   ├─► LLMService       ──► AsyncGroq (qwen/qwen3.8-27b, stream=True)
   └─► SQLite           ──► Document Registry & Conversation History
```

## Environment Setup

### 1. Obtain a Groq API Key

1. Sign in at [GroqCloud Console](https://console.groq.com/).
2. Navigate to **API Keys** and create a new key.
3. Copy the key (`gsk_...`) and keep it private—never commit it to Git or expose it to the frontend.

### 2. Backend Environment (`backend/.env`)

Copy `backend/.env.example` to `backend/.env` and set your `GROQ_API_KEY`:

```env
APP_NAME=AI Knowledge Assistant
APP_VERSION=1.0.0
ALLOWED_ORIGINS=http://localhost:3000

UPLOAD_FOLDER=uploads
MAX_UPLOAD_SIZE=20971520
CHUNK_SIZE=500
CHUNK_OVERLAP=100
CHROMA_DB_PATH=chroma_db
CHROMA_COLLECTION=documents
EMBEDDING_MODEL=sentence-transformers/all-MiniLM-L6-v2

LLM_PROVIDER=groq
GROQ_API_KEY=your_groq_api_key_here
GROQ_MODEL=qwen/qwen3.8-27b

LLM_TEMPERATURE=0.2
LLM_MAX_TOKENS=1024
LLM_INPUT_TOKEN_BUDGET=4096
LLM_TIMEOUT=60
LLM_MAX_RETRIES=2
```

### 3. Frontend Environment (`frontend/.env.local`)

```env
NEXT_PUBLIC_API_URL=http://127.0.0.1:8000
```

## Run Locally

### 1. Clone the Repository

```bash
git clone https://github.com/iamamohan/intelchat-ai.git
cd intelchat-ai
```

### 2. Backend Setup

```bash
cd backend
python -m venv venv
```

Activate the virtual environment:
- **Windows**: `venv\Scripts\activate`
- **Linux / macOS**: `source venv/bin/activate`

Install dependencies and start the server:

```bash
pip install -r requirements.txt
uvicorn app.main:app --reload
```

Backend API will be available at `http://127.0.0.1:8000` (Swagger docs at `/docs`).

### 3. Frontend Setup

Open a new terminal:

```bash
cd frontend
npm install
npm run dev
```

Open **http://localhost:3000** in your browser.

## Deployment Instructions

- **Frontend (Vercel)**: Deploy `frontend/` with `NEXT_PUBLIC_API_URL` pointing to your deployed backend URL.
- **Backend (Render / Cloud VM)**:
  - Set all environment variables from `backend/.env.example` (including `GROQ_API_KEY` and production `ALLOWED_ORIGINS`).
  - Attach a **persistent disk** for `chroma_db/`, `uploads/`, and `document_registry.db` so indexed documents and chat history survive restarts.
  - Provision at least **2 GB RAM** (1 GB+ is consumed by PyTorch, Sentence Transformers, and ChromaDB).

## Free-Tier Limitations & Privacy

- **Groq Free Tier (`qwen/qwen3.8-27b`)**: 10 Requests/Min (RPM), 100 Requests/Day (RPD), 8,000 Tokens/Min (TPM), 200,000 Tokens/Day (TPD). IntelChat enforces a 4,096-token input budget, 1,024-token output cap, local title generation, and selective query rewriting to stay within these limits.
- **External Inference & Privacy**: Retrieved document chunks and user questions are sent over HTTPS to the Groq Cloud API for inference. Do not upload confidential or regulated documents unless your Groq plan and data policies permit external processing.

## Author

**Mohan Kumar**
- GitHub: https://github.com/iamamohan
- LinkedIn: https://www.linkedin.com/in/mohan-kumar-sa
- Portfolio: https://amohanverse.netlify.app/
