"""
BioBERT Embeddings Module

Provides domain-specific biomedical embeddings using PubMedBERT/BioBERT
for semantic search capabilities.
"""

from sentence_transformers import SentenceTransformer
import torch
from typing import List, Optional
import os


class BioBERTEmbedder:
    """
    BioBERT/PubMedBERT embedding generator for biomedical text.

    Uses sentence-transformers with a biomedical-specific model fine-tuned on
    PubMed literature, SNLI, SciTail, MedNLI, and STSB datasets.
    """

    def __init__(self, model_name: str = None):
        """
        Initialize the BioBERT embedder.

        Args:
            model_name: HuggingFace model name. Defaults to PubMedBERT fine-tuned model.
        """
        if model_name is None:
            model_name = os.getenv(
                "EMBEDDING_MODEL",
                "pritamdeka/PubMedBERT-mnli-snli-scinli-scitail-mednli-stsb"
            )

        print(f"Loading embedding model: {model_name}")
        self.model_name = model_name
        self.model = SentenceTransformer(model_name)

        # Use GPU if available
        self.device = "cuda" if torch.cuda.is_available() else "cpu"
        self.model.to(self.device)

        # Get embedding dimension
        self.dimension = self.model.get_sentence_embedding_dimension()
        print(f"Embedding model loaded on {self.device}, dimension: {self.dimension}")

    def embed_texts(self, texts: List[str], batch_size: int = 32, show_progress: bool = False) -> List[List[float]]:
        """
        Generate embeddings for a batch of texts.

        Args:
            texts: List of text strings to embed
            batch_size: Batch size for encoding (default: 32)
            show_progress: Show progress bar (default: False)

        Returns:
            List of embeddings (each embedding is a list of floats)
        """
        if not texts:
            return []

        # Filter out None/empty texts
        valid_texts = [text if text else "" for text in texts]

        embeddings = self.model.encode(
            valid_texts,
            batch_size=batch_size,
            show_progress_bar=show_progress,
            convert_to_numpy=True,
            normalize_embeddings=False  # Neo4j will normalize for cosine similarity
        )

        return embeddings.tolist()

    def embed_single(self, text: str) -> Optional[List[float]]:
        """
        Generate embedding for a single text.

        Args:
            text: Text string to embed

        Returns:
            Embedding as list of floats, or None if text is empty
        """
        if not text or not text.strip():
            return None

        # Truncate if needed
        max_chars = int(os.getenv("EMBEDDING_MAX_CHARS", "4000"))
        if len(text) > max_chars:
            text = text[:max_chars]

        embedding = self.model.encode(
            [text],
            convert_to_numpy=True,
            normalize_embeddings=False
        )

        return embedding[0].tolist()

    def get_dimension(self) -> int:
        """Get the embedding dimension."""
        return self.dimension

    def get_model_name(self) -> str:
        """Get the model name/identifier."""
        return self.model_name


# Singleton instance for reuse
_embedder_instance: Optional[BioBERTEmbedder] = None


def get_embedder() -> BioBERTEmbedder:
    """
    Get or create the singleton BioBERT embedder instance.

    Returns:
        BioBERTEmbedder instance
    """
    global _embedder_instance
    if _embedder_instance is None:
        _embedder_instance = BioBERTEmbedder()
    return _embedder_instance


def embed_text(text: str) -> Optional[List[float]]:
    """
    Convenience function to embed a single text.

    Args:
        text: Text to embed

    Returns:
        Embedding vector or None
    """
    if not os.getenv("EMBEDDINGS_ENABLED", "false").lower() == "true":
        return None

    embedder = get_embedder()
    return embedder.embed_single(text)


def embed_texts_batch(texts: List[str], batch_size: int = 32) -> List[List[float]]:
    """
    Convenience function to embed multiple texts.

    Args:
        texts: List of texts to embed
        batch_size: Batch size for encoding

    Returns:
        List of embedding vectors
    """
    if not os.getenv("EMBEDDINGS_ENABLED", "false").lower() == "true":
        return [None] * len(texts)

    embedder = get_embedder()
    return embedder.embed_texts(texts, batch_size=batch_size)
