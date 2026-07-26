from types import SimpleNamespace
from unittest.mock import patch

from core import vanna_custom


def test_preload_bge_returns_disabled_embedding_when_offline_startup_disabled():
    settings = SimpleNamespace(
        bge_m3_allow_network_on_startup=False,
        bge_m3_mirror_endpoint="https://hf-mirror.com",
    )

    with patch.object(vanna_custom, "get_settings", return_value=settings):
        with patch.object(
            vanna_custom.embedding_functions,
            "SentenceTransformerEmbeddingFunction",
            side_effect=RuntimeError("offline"),
        ):
            embedding_function = vanna_custom._preload_global_bge_embedding()

    assert isinstance(embedding_function, vanna_custom.DisabledBgeEmbeddingFunction)
    assert embedding_function.name() == "sentence_transformer"
