import threading

import anyio
from fastembed import TextEmbedding

from clients.embedding.embedding_client import EmbeddingClient
from schemes.dto.embedding import DenseEmbedResult


class FastEmbedEmbeddingClient(EmbeddingClient):
    """
    FastEmbed Dense 임베딩

    모델(수 GB)은 생성자가 아니라 첫 임베딩 호출 때 내려받아 로드한다.
    import 시점에 카탈로그가 만들어져도 실제로 고른 적 없는 모델은 받지 않는다.
    """

    def __init__(self, model_name: str, dimension: int) -> None:
        self._model_name = model_name
        self._dimension = dimension
        self._model: TextEmbedding | None = None
        self._model_lock = threading.Lock()

    @property
    def model_name(self) -> str:
        return self._model_name

    @property
    def dimension(self) -> int:
        return self._dimension

    def _get_model(self) -> TextEmbedding:
        """
        모델 지연 로드(최초 1회, 스레드 안전)

        Returns:
            TextEmbedding: 로드된 fastembed 모델
        """
        # 임베딩은 to_thread 워커 스레드에서 돌므로 첫 호출이 겹쳐도 1회만 로드한다.
        # 로드 실패 시 None으로 남아 다음 호출에서 다시 시도한다.
        with self._model_lock:
            if self._model is None:
                self._model = TextEmbedding(model_name=self._model_name)
            return self._model

    async def embed_documents(self, texts: list[str]) -> DenseEmbedResult:
        def _run() -> list[list[float]]:
            return [vector.tolist() for vector in self._get_model().embed(texts)]

        vectors = await anyio.to_thread.run_sync(_run)
        # 로컬 모델은 API 토큰 개념이 없으므로 tokens=None.
        return DenseEmbedResult(vectors=vectors, tokens=None)

    async def embed_query(self, text: str) -> list[float]:
        def _run() -> list[float]:
            return next(iter(self._get_model().query_embed([text]))).tolist()

        return await anyio.to_thread.run_sync(_run)
