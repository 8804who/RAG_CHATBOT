import threading

import anyio

from fastembed import SparseTextEmbedding

from schemes.dto.embedding import SparseVector
from clients.embedding.sparse_encoder import SparseEncoder


class BM25SparseEncoder(SparseEncoder):
    """
    BM25 기반 Sparse 인코더

    모델은 생성자가 아니라 첫 인코딩 호출 때 내려받아 로드한다.
    """

    def __init__(self, model_name: str = "Qdrant/bm25") -> None:
        self._model_name = model_name
        self._model: SparseTextEmbedding | None = None
        self._model_lock = threading.Lock()

    def _get_model(self) -> SparseTextEmbedding:
        """
        모델 지연 로드(최초 1회, 스레드 안전)

        Returns:
            SparseTextEmbedding: 로드된 fastembed BM25 모델
        """
        # 인코딩은 to_thread 워커 스레드에서 돌므로 첫 호출이 겹쳐도 1회만 로드한다.
        # 로드 실패 시 None으로 남아 다음 호출에서 다시 시도한다.
        with self._model_lock:
            if self._model is None:
                self._model = SparseTextEmbedding(model_name=self._model_name)
            return self._model

    async def encode_documents(self, texts: list[str]) -> list[SparseVector]:
        def _run() -> list[SparseVector]:
            return [
                SparseVector(
                    indices=embedding.indices.tolist(),
                    values=embedding.values.tolist(),
                )
                for embedding in self._get_model().embed(texts)
            ]

        return await anyio.to_thread.run_sync(_run)

    async def encode_query(self, text: str) -> SparseVector:
        def _run() -> SparseVector:
            embedding = next(iter(self._get_model().query_embed([text])))
            return SparseVector(
                indices=embedding.indices.tolist(),
                values=embedding.values.tolist(),
            )

        return await anyio.to_thread.run_sync(_run)
