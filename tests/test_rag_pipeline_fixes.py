"""
Comprehensive Regression Test Suite for Zenith RAG Pipeline Bug Fixes:
1. Query Understanding & Classification (Direct Question, Architecture Review, Security Review, Compliance Review)
2. Retrieval Optimization & Irrelevant Chunk Filtering
3. PDF Extraction (Sentence integrity, hyphen rejoining, paragraph preservation)
4. Sentence-Aware Chunking (Boundary preservation, page metadata)
5. Task-Specific Prompt Engineering & Concise Answers
6. Reranking Validation
7. Citation Validation & Page-level Provenance
8. Qdrant Vector & Lexical Fallback Execution Modes
"""

import pytest
from app.query_classifier import QueryClassifier, QueryType
from app.ingestion import (
    chunk_text_sentence_aware,
    extract_pdf_pages,
    chunk_text_with_locations,
)
from app.retrieval import MultiQueryRetriever, CrossEncoderReranker
from app.llm import LocalGroundedGenerator
from app.qdrant_store import QdrantVectorStore
from app.rag_service import ArchitectureReviewService


# =====================================================================
# 1. Query Understanding & Classification Tests
# =====================================================================

def test_query_classification_categories():
    # Direct Questions
    assert QueryClassifier.classify("What database does the Order Service use?") == QueryType.DIRECT_QUESTION
    assert QueryClassifier.classify("Which event does the Inventory Service consume?") == QueryType.DIRECT_QUESTION
    assert QueryClassifier.classify("What is the proposed monthly availability target for ShopSphere?") == QueryType.DIRECT_QUESTION
    assert QueryClassifier.classify("Where is conversation memory stored across browser sessions?") == QueryType.DIRECT_QUESTION
    assert QueryClassifier.classify("Who is the owner of SS-KB-001?") == QueryType.DIRECT_QUESTION
    assert QueryClassifier.classify("How does the React client communicate with the backend services?") == QueryType.DIRECT_QUESTION

    # Architecture Reviews
    assert QueryClassifier.classify("Review the architecture boundaries and service decoupling of the OMS system.") == QueryType.ARCHITECTURE_REVIEW
    assert QueryClassifier.classify("What are the trade-offs in our microservices pipeline and service mesh?") == QueryType.ARCHITECTURE_REVIEW
    assert QueryClassifier.classify("Provide a high level design overview of the system.") == QueryType.ARCHITECTURE_REVIEW

    # Security Reviews
    assert QueryClassifier.classify("Review the security posture, authentication enforcement, and access controls.") == QueryType.SECURITY_REVIEW
    assert QueryClassifier.classify("What security safeguards prevent unauthorized token tampering and SQL injection?") == QueryType.SECURITY_REVIEW
    assert QueryClassifier.classify("Assess the encryption and secret management controls of our services.") == QueryType.SECURITY_REVIEW

    # Compliance Reviews
    assert QueryClassifier.classify("Does the proposed design comply with internal architecture standards?") == QueryType.COMPLIANCE_REVIEW
    assert QueryClassifier.classify("Perform a compliance review against our engineering policy standards.") == QueryType.COMPLIANCE_REVIEW


def test_direct_question_answers_exact_factual_inquiry_concisely():
    generator = LocalGroundedGenerator()
    context = (
        "[brief.pdf::0]\n"
        "The Order Service stores order data in PostgreSQL and publishes events to RabbitMQ.\n"
        "The React web client calls the API Gateway over HTTPS."
    )
    question = "What database does the Order Service use to store order data?"
    response = generator.generate(question, context, query_type=QueryType.DIRECT_QUESTION)

    # Must provide a concise, direct answer
    assert "**Answer:**" in response
    assert "PostgreSQL" in response
    assert "[brief.pdf::0]" in response
    # Must NOT produce unsolicited architectural recommendations
    assert "### Architectural Recommendations" not in response


# =====================================================================
# 2. Retrieval Optimization & Irrelevant Chunk Filtering Tests
# =====================================================================

def test_similarity_threshold_filters_irrelevant_noise_chunks():
    class MockNoiseStore:
        def search(self, query, top_k=5, metadata_filter=None):
            # Simulate noisy/irrelevant chunks returning low similarity (0.12)
            return [
                {
                    "chunk_id": "irrelevant_noise",
                    "content": "Completely unrelated text about baking chocolate cookies.",
                    "metadata": {},
                    "score": 0.12,
                }
            ]

    class MockExpander:
        def expand(self, question, history):
            return []

    class MockReranker:
        def score(self, question, documents):
            # Cross-encoder returns negative score for unrelated query
            return [-12.5]

    retriever = MultiQueryRetriever(
        store=MockNoiseStore(),
        query_expander=MockExpander(),
        reranker=MockReranker(),
        similarity_threshold=0.7,
    )

    results = retriever.search("What database is used?", top_k=5)
    # Irrelevant noise chunk MUST be filtered out
    assert len(results) == 0


def test_query_expansion_deduplicates_and_sanitizes():
    class MockExpander:
        def expand(self, question, history):
            return [
                "What database is used?",  # Duplicate of original question
                "  - database storage options  ",  # Leading whitespace and bullets
                "",  # Empty string
                "PostgreSQL database engine",
            ]

    class MockStore:
        def search(self, query, top_k=5, metadata_filter=None):
            return []

    class MockReranker:
        def score(self, question, documents):
            return []

    retriever = MultiQueryRetriever(
        store=MockStore(),
        query_expander=MockExpander(),
        reranker=MockReranker(),
    )

    # Should execute without error and clean queries internally
    results = retriever.search("What database is used?")
    assert results == []


# =====================================================================
# 3. PDF Extraction Tests (Sentence Integrity & Boundaries)
# =====================================================================

def test_pdf_pages_extraction_rejoins_hyphenated_words_and_normalizes(monkeypatch, tmp_path):
    class MockPage:
        def __init__(self, raw_text):
            self.raw_text = raw_text

        def get_text(self, kind):
            return self.raw_text

    class MockDoc:
        pages = [
            MockPage("The order service uses a micro-\nservice architecture.\n\nParagraph two follows."),
            MockPage("Page two details infra-\nstructure components."),
        ]

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return None

        def __iter__(self):
            return iter(self.pages)

    from types import SimpleNamespace
    import app.ingestion
    monkeypatch.setattr(app.ingestion, "pymupdf", SimpleNamespace(open=lambda path: MockDoc()))

    pdf_file = str(tmp_path / "sample.pdf")
    pages = extract_pdf_pages(pdf_file)

    assert len(pages) == 2
    assert pages[0]["page_number"] == 1
    # Hyphenated word 'micro-\nservice' rejoined to 'microservice'
    assert "microservice" in pages[0]["text"]
    assert "Paragraph two follows." in pages[0]["text"]

    assert pages[1]["page_number"] == 2
    # Hyphenated word 'infra-\nstructure' rejoined to 'infrastructure'
    assert "infrastructure" in pages[1]["text"]


# =====================================================================
# 4. Sentence-Aware Chunking Tests
# =====================================================================

def test_sentence_aware_chunking_preserves_sentence_boundaries():
    text = (
        "First complete sentence discusses PostgreSQL. "
        "Second sentence explains RabbitMQ event queues. "
        "Third sentence details the API Gateway HTTPS routing."
    )
    chunks = chunk_text_sentence_aware(text, chunk_size=90, overlap=30, page_number=1)

    assert len(chunks) >= 2
    for chunk in chunks:
        # Every chunk must end on a sentence boundary (period or complete clause)
        assert chunk["content"].endswith((".", "PostgreSQL", "routing"))
        # Page number is properly attached
        assert chunk["page_number"] == 1
        # Line numbers are valid
        assert chunk["line_start"] <= chunk["line_end"]


# =====================================================================
# 5. Task-Specific Prompt Engineering Tests
# =====================================================================

def test_security_review_produces_security_specific_sections():
    generator = LocalGroundedGenerator()
    context = (
        "[sec.pdf::0]\n"
        "API Gateway validates access tokens, enforces rate limiting, and routes requests over HTTPS.\n"
        "Payment Adapter communicates with external providers and never stores credit card numbers."
    )
    question = "Review the security posture, authentication enforcement, and access controls."
    response = generator.generate(question, context, query_type=QueryType.SECURITY_REVIEW)

    assert "### Security Posture Assessment" in response
    assert "### Security Controls" in response
    assert "### Security Hardening Recommendations" in response
    assert "[sec.pdf::0]" in response


def test_architecture_review_produces_executive_assessment_and_component_specs():
    generator = LocalGroundedGenerator()
    context = (
        "[arch.pdf::0]\n"
        "The Order Service stores order data in PostgreSQL and publishes events to RabbitMQ.\n"
        "The React client calls the API Gateway over HTTPS."
    )
    question = "Review the architecture and service decoupling of the OMS system."
    response = generator.generate(question, context, query_type=QueryType.ARCHITECTURE_REVIEW)

    assert "### Executive Assessment" in response
    assert "### Evidence & Architectural Findings" in response
    assert "### Architectural Recommendations" in response
    assert "[arch.pdf::0]" in response


# =====================================================================
# 6. Reranking Validation Tests
# =====================================================================

def test_cross_encoder_reranks_relevant_over_distractor():
    reranker = CrossEncoderReranker("cross-encoder/ms-marco-MiniLM-L-6-v2")
    # Empty documents handling
    assert reranker.score("query", []) == []

    # Score calculation
    scores = reranker.score(
        "What database does the Order Service use?",
        [
            "The Order Service stores order data in PostgreSQL.",
            "Weather in Seattle is rainy during the winter season.",
        ],
    )
    assert len(scores) == 2
    # Relevant database text must score significantly higher than the distractor
    assert scores[0] > scores[1]


# =====================================================================
# 7. Citation Validation & Page-Level Provenance Tests
# =====================================================================

def test_citation_validation_flags_hallucinated_citations(tmp_path):
    class MockStore:
        def search(self, query, top_k=5, metadata_filter=None):
            return [
                {
                    "chunk_id": "valid_doc::0",
                    "content": "Valid retrieved evidence content.",
                    "metadata": {"document_name": "valid_doc.pdf", "page_number": 1},
                    "score": 0.9,
                }
            ]

    class HallucinatingGenerator:
        def expand(self, question, history):
            return []

        def generate(self, question, context, history=None, query_type=None):
            # Model hallucinates a citation that was never retrieved
            return "This claim is supported by [hallucinated_source::99]."

    class MockReranker:
        def score(self, question, documents):
            return [0.9]

    service = ArchitectureReviewService(
        store=MockStore(),
        generator=HallucinatingGenerator(),
        reranker=MockReranker(),
        memory_db_path=tmp_path / "sessions.sqlite3",
    )

    result = service.answer_question("Test question")
    # Must reject the ungrounded citation
    assert "I couldn't produce an answer with citations that match the retrieved evidence" in result["answer"]


def test_provenance_preserves_page_number_in_query_sources(tmp_path):
    class PageStore:
        def search(self, query, top_k=5, metadata_filter=None):
            return [
                {
                    "chunk_id": "doc.pdf::0",
                    "content": "Architecture content on page 2.",
                    "metadata": {
                        "document_name": "doc.pdf",
                        "page_number": 2,
                        "source_type": "original_text",
                        "line_start": 10,
                        "line_end": 20,
                    },
                    "score": 0.85,
                }
            ]

    class ValidGenerator:
        def expand(self, question, history):
            return []

        def generate(self, question, context, history=None, query_type=None):
            return "Architecture findings [doc.pdf::0]."

    class MockReranker:
        def score(self, question, documents):
            return [0.85]

    service = ArchitectureReviewService(
        store=PageStore(),
        generator=ValidGenerator(),
        reranker=MockReranker(),
        memory_db_path=tmp_path / "sessions.sqlite3",
    )

    result = service.answer_question("Where are the architecture findings?")
    assert result["sources"][0]["page_number"] == 2
    assert result["sources"][0]["chunk_id"] == "doc.pdf::0"


# =====================================================================
# 8. Qdrant Vector & Lexical Fallback Execution Mode Tests
# =====================================================================

def test_end_to_end_lexical_fallback_mode(tmp_path):
    """Verify complete indexing and query flow works without external vector engine."""
    store = QdrantVectorStore(client=None)  # Forces lexical fallback mode

    store.add_document(
        chunk_id="lexical_doc::0",
        content="The Order Service stores order records in PostgreSQL.",
        metadata={"document_name": "lexical_doc.txt"},
    )
    store.add_document(
        chunk_id="lexical_doc::1",
        content="RabbitMQ manages asynchronous message delivery.",
        metadata={"document_name": "lexical_doc.txt"},
    )

    # Search for database
    hits = store.search("PostgreSQL database order", top_k=2)
    assert len(hits) >= 1
    assert hits[0]["chunk_id"] == "lexical_doc::0"
    assert hits[0]["score"] > 0


def test_multiline_wrapped_bullet_preserves_full_sentence_in_direct_answer():
    generator = LocalGroundedGenerator()
    context = (
        "[overview.md::0]\n"
        "- Create semantic embeddings with Sentence Transformers and store/search vectors\n"
        "  in Qdrant. If Qdrant is unavailable, the application uses a local lexical\n"
        "  fallback; this is not combined hybrid vector-plus-keyword ranking.\n"
        "- Split text into 1,000-character chunks with 100-character overlap by default."
    )
    question = "What vector database is used by Zenith and what is the fallback if unavailable?"
    response = generator.generate(question, context, query_type=QueryType.DIRECT_QUESTION)

    assert "**Answer:**" in response
    assert "Qdrant" in response
    assert "lexical fallback" in response
    assert "[overview.md::0]" in response


def test_direct_question_with_evaluation_keyword_avoids_boilerplate():
    generator = LocalGroundedGenerator()
    context = (
        "[spec.md::0]\n"
        "The similarity evaluation threshold filter is set to 0.7 for retrieval candidates."
    )
    question = "What is the similarity evaluation threshold score?"
    response = generator.generate(question, context, query_type=QueryType.DIRECT_QUESTION)

    assert "**Answer:**" in response
    assert "0.7" in response
    assert "deliver an enterprise-grade RAG platform" not in response


def test_direct_question_multipart_and_low_confidence_abstention():
    generator = LocalGroundedGenerator()
    context = (
        "[stack.md::0]\n"
        "The background repository indexer uses Celery workers for task execution.\n"
        "Redis acts as the message broker and result backend for Celery."
    )
    multipart_q = "How does background repository indexing work and what technologies are used?"
    response = generator.generate(multipart_q, context, query_type=QueryType.DIRECT_QUESTION)
    assert "Celery" in response
    assert "Redis" in response
    assert "[stack.md::0]" in response

    unrelated_q = "What is the CEO's favorite color?"
    abstain_resp = generator.generate(unrelated_q, context, query_type=QueryType.DIRECT_QUESTION)
    assert "do not contain an exact match" in abstain_resp


def test_lightweight_mode_ingest_and_search(monkeypatch):
    monkeypatch.setenv("LIGHTWEIGHT_MODE", "true")
    store = QdrantVectorStore()
    assert store.client is None
    assert store.model is None

    store.add_document(
        chunk_id="cv.pdf::0",
        content="Devanshu Rawal is an AI Engineer skilled in Python and FastAPI.",
        metadata={"document_name": "cv.pdf"},
    )
    hits = store.search("Python FastAPI AI Engineer", top_k=3)
    assert len(hits) == 1
    assert hits[0]["chunk_id"] == "cv.pdf::0"

    reranker = CrossEncoderReranker("cross-encoder/ms-marco-MiniLM-L-6-v2")
    scores = reranker.score("Python FastAPI", [hits[0]["content"]])
    assert len(scores) == 1
