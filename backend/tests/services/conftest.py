from collections.abc import Callable

import pytest

from schemes.dto.qdrant import CollectionDetail, DenseVectorDetail, SparseVectorDetail


def _build_collection_detail(
    dense: bool = True, sparse: bool = True
) -> CollectionDetail:
    """
    dense/sparse vector 구성을 고른 CollectionDetail 생성

    Parameters:
        dense(bool): dense vector "dense" 포함 여부
        sparse(bool): sparse vector "sparse" 포함 여부

    Returns:
        CollectionDetail: 컬렉션 "docs" 상세 정보
    """
    return CollectionDetail(
        name="docs",
        status="green",
        points_count=0,
        dense_vectors=(
            {"dense": DenseVectorDetail(size=3, distance="Cosine", on_disk=False)}
            if dense
            else {}
        ),
        sparse_vectors=(
            {"sparse": SparseVectorDetail(modifier="idf", on_disk=False)}
            if sparse
            else {}
        ),
        indexing_threshold=None,
        default_segment_number=None,
    )


@pytest.fixture
def collection_detail() -> Callable[..., CollectionDetail]:
    """
    CollectionDetail 빌더 제공

    Returns:
        Callable[..., CollectionDetail]: (dense, sparse) 플래그를 받는 빌더
    """
    return _build_collection_detail
