# Retrieval evaluation (Module 6)

**Question:** which search mode should answers use by default (`ANSWER_SEARCH_MODE`)?
**Answer: `hybrid`** (dense + BM25 fused with Reciprocal Rank Fusion). It has the best MRR and Recall on
both exact-term and paraphrased questions. The cross-encoder reranker made ranking *worse* on this corpus
and adds about 2 s per query on CPU.

## Setup

| | |
|---|---|
| Corpus | [`encode/httpx`](https://github.com/encode/httpx) `docs/**/*.md`, pinned to commit `e347fb5` (BSD-3-Clause): 23 files, ~130 KB |
| Ingestion | the product's own GitHub connector and chunking (~1,000 characters, 150 overlap, Markdown heading paths) |
| Models | `BAAI/bge-small-en-v1.5` (dense), `Qdrant/bm25` (sparse), `Xenova/ms-marco-MiniLM-L-6-v2` (reranker, 30 candidates); CPU only |
| Questions | 30 in [`questions.json`](questions.json): 14 **exact-term** (contain the identifier, e.g. `NO_PROXY`, `sni_hostname`) and 16 **paraphrased** (avoid the docs' wording, e.g. "give up sooner when a server is slow" for timeouts) |
| Relevance | per file. Every file that answers a question is listed; a passage counts if it comes from one of them |
| Metrics | Recall@5 and Recall@10 (share of relevant files among the top 5/10 passages), MRR (1 / rank of the first relevant passage) |
| Runs | 3 search passes, metrics averaged (see "Run-to-run variation") |
| Reproduce | `cd backend && .venv/Scripts/python -m eval.run_eval` (Postgres, Qdrant and internet access needed; ~2 min) |

The decision rule was fixed before the first run: best MRR wins (ties broken by Recall@5). A mode that needs
the reranker (+~330 MB RAM, extra latency) has to beat the best mode without it by at least 0.03 MRR.

## Results

### All 30 questions (mean of 3 runs)

| Mode | Recall@5 | Recall@10 | MRR | MRR range | Missed in top 10 | Median latency |
|---|---|---|---|---|---|---|
| dense | 0.917 | 0.967 | 0.876 | 0.876–0.876 | 0 | 40 ms |
| bm25 | 0.867 | 0.883 | 0.747 | 0.747–0.747 | 2 | 25 ms |
| **hybrid** | **0.950** | **0.983** | **0.901** | 0.884–0.918 | 0 | 33 ms |
| hybrid_rerank | 0.867 | 0.950 | 0.869 | 0.869–0.869 | 0 | 2,096 ms |

### Exact-term questions (14)

| Mode | Recall@5 | Recall@10 | MRR |
|---|---|---|---|
| dense | 0.964 | 1.000 | 0.964 |
| bm25 | 1.000 | 1.000 | 0.964 |
| **hybrid** | **1.000** | **1.000** | **0.988** |
| hybrid_rerank | 1.000 | 1.000 | 0.964 |

### Paraphrased questions (16)

| Mode | Recall@5 | Recall@10 | MRR |
|---|---|---|---|
| dense | 0.875 | 0.938 | 0.799 |
| bm25 | 0.750 | 0.781 | 0.557 |
| **hybrid** | **0.906** | **0.969** | **0.825** |
| hybrid_rerank | 0.750 | 0.906 | 0.785 |

Latency is the search request only: in-process API, warm models, laptop CPU.

## What the data says

1. **Hybrid is the best default.** It wins on both question types. On exact terms it is almost perfect
   (MRR 0.988), and on paraphrases it still beats dense alone (0.825 vs 0.799). Fusion did not trade one
   type for the other.
2. **BM25 alone is not enough for how people ask.** It is fine on identifiers (Recall@5 1.000) but falls
   to MRR 0.557 on paraphrases. It missed two questions entirely: "give up sooner when a server is slow"
   (timeouts) and "turn the body of a reply into a Python dictionary" (`.json()`).
3. **The reranker hurts here.** It lowered MRR by 0.032 compared with hybrid and Recall@5 from 0.950 to
   0.867, and it costs ~2 s per query. Examples: for "turn the body of a reply into a Python dictionary" it
   moved quickstart's `.json()` passage from rank 2 to rank 6. For "most simultaneous sockets" it pushed
   `resource-limits.md` from rank 1 to rank 7. A likely cause: MS MARCO, its training data, is web search
   snippets, while these passages are short prose mixed with code. The reranker stays available as a search
   mode, but nothing here justifies its memory on the 512 MB production server (`RERANK_ENABLED=false`
   there, as planned).
4. **Remaining weak spots (hybrid)** are all paraphrases where a broader page outranks the specific one:
   - "migrating from the older requests package": `compatibility.md` at rank 5, behind passages that
     mention `requests` in passing;
   - "does the library go to the new location on its own" (redirects): rank 3, behind `contributing.md`;
   - "body into a Python dictionary", "Trio rather than the standard event loop" and "give up sooner when
     slow": rank 2.

   No question missed the top 10 in any run, and in the recorded run the first relevant passage was never
   below rank 5. So the answer step, which reads the top 6 passages, got the right evidence for all 30
   questions.

## Run-to-run variation

Dense, BM25 and the reranker are deterministic. Hybrid varies slightly (MRR 0.884–0.918 over 3 runs; one
earlier single run gave 0.918, another 0.933). RRF gives two passages *exactly* the same score when their
ranks mirror each other (1st + 3rd vs 3rd + 1st), and Qdrant orders such ties arbitrarily. Hybrid's
*worst* run is still above dense, so the conclusion does not depend on the tie order.

## Limitations

- One corpus (developer docs, English) and 30 questions. Differences of about 0.03 MRR (one question moving
  one rank) are within noise; the gaps between hybrid and BM25 or the reranker are larger than that.
- The questions and relevance labels were written by the same team that built the system, from the
  documents and before any search was run. Paraphrases were written to avoid the documents' wording, but
  they are still not real user questions. The feedback buttons (thumbs up/down on answers) will provide
  real ones.
- Relevance is judged per file, not per passage. A hit from the right file may still be the wrong section
  of a long file such as `quickstart.md`.
- Chunk size and overlap were not tuned. The evaluation compares search modes at the product's defaults.

## Decision

`ANSWER_SEARCH_MODE` stays **`hybrid`** (the M5 default), now backed by data. The reranker's gain is
−0.032 MRR, far below the +0.03 it needed. Re-run this evaluation after changing models, chunking or
fusion. The script and the pinned commit make the numbers reproducible (`results.json` has every
question's ranks).
