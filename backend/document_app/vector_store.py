import os
import logging
from django.conf import settings

logger = logging.getLogger(__name__)

_model = None


def get_embedding_model():
    global _model
    if _model is None:
        logger.info("Loading embedding model...")
        from sentence_transformers import SentenceTransformer

        _model = SentenceTransformer("all-MiniLM-L6-v2", device="cpu")
        _model.max_seq_length = 256
        logger.info("Embedding model loaded")
    return _model


_client = None


def _get_client():
    global _client
    if _client is None:
        import chromadb
        from chromadb.config import Settings

        if settings.CHROMA_HOST:
            _client = server_client(
                settings.CHROMA_HOST, settings.CHROMA_PORT, settings.CHROMA_SSL
            )
            return _client
        _client = chromadb.PersistentClient(
            path=os.path.join(settings.BASE_DIR, "chroma_db"),
            settings=Settings(
                anonymized_telemetry=False,
                allow_reset=False,
                is_persistent=True,
            ),
        )
    return _client


def get_user_collection(user_id: int):
    collection_name = f"user_{user_id}"
    # New collections use cosine explicitly. Existing collections keep their
    # original space until the reindex command rebuilds them.
    return _get_client().get_or_create_collection(
        name=collection_name, metadata={"hnsw:space": settings.RETRIEVAL_METRIC}
    )


def server_client(host, port, ssl=False):
    import chromadb
    from chromadb.config import Settings

    return chromadb.HttpClient(
        host=host, port=port, ssl=ssl, settings=Settings(anonymized_telemetry=False)
    )
