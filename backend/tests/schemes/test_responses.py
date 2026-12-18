from datetime import datetime, timedelta, timezone

import pytest

from schemes.responses import DocumentStatusResponse


def _response(
    status: str = "EMBEDDING",
    total_chunks: int | None = 10,
    indexed_chunks: int = 0,
    started_seconds_ago: int | None = None,
) -> DocumentStatusResponse:
    """
    문서 doc1 진행 상태 응답 생성

    Parameters:
        status(str): 문서 상태
        total_chunks(int | None): 총 청크 수(청킹 전이면 None)
        indexed_chunks(int): 적재 완료 청크 수
        started_seconds_ago(int | None): 임베딩 시작 후 경과 초(None이면 미시작)

    Returns:
        DocumentStatusResponse: 진행 상태 응답
    """
    started_at = (
        None
        if started_seconds_ago is None
        else datetime.now(timezone.utc) - timedelta(seconds=started_seconds_ago)
    )
    return DocumentStatusResponse(
        document_id="doc1",
        status=status,
        filename="a.txt",
        total_chunks=total_chunks,
        indexed_chunks=indexed_chunks,
        embedding_started_at=started_at,
    )


@pytest.mark.parametrize(
    ("status", "total_chunks", "indexed_chunks", "expected"),
    [
        ("UPLOADED", None, 0, 0.0),
        ("EMBEDDING", 10, 5, 50.0),
        ("INDEXED", 10, 11, 100.0),
    ],
    ids=["no_total_chunks", "partial_progress", "completed_clamped"],
)
def test_progress_percent_success_with_chunk_counts(
    status, total_chunks, indexed_chunks, expected
):
    """
    진행률 계산(성공) - 청킹 전 / 일부 적재 / 완료(초과 적재 방어)

    입력 데이터
        - UPLOADED(total None, indexed 0) / EMBEDDING(10, 5) / INDEXED(10, 11, 중복 커밋)

    예상 출력 데이터
        - 0.0 / 50.0 / 100.0(clamp)
    """
    response = _response(status, total_chunks, indexed_chunks)

    assert response.progress_percent == expected


@pytest.mark.parametrize(
    ("status", "total_chunks", "indexed_chunks", "started_seconds_ago"),
    [
        ("UPLOADED", None, 0, None),
        ("EMBEDDING", 10, 0, 5),
        ("INDEXED", 10, 10, 10),
        ("FAILED", 10, 3, 10),
    ],
    ids=["no_total_chunks", "no_progress_yet", "indexed_status", "failed_status"],
)
def test_estimated_seconds_remaining_success_with_unknown_estimate(
    status, total_chunks, indexed_chunks, started_seconds_ago
):
    """
    잔여 시간 추정(성공) - 추정할 수 없거나 보여주지 않는 경우

    입력 데이터
        - total_chunks 미확정(UPLOADED)
        - 5초 경과했지만 적재 청크 0개(속도 미상)
        - 종결 상태 INDEXED / FAILED

    예상 출력 데이터
        - None
    """
    response = _response(status, total_chunks, indexed_chunks, started_seconds_ago)

    assert response.estimated_seconds_remaining is None


def test_estimated_seconds_remaining_success_with_linear_estimate():
    """
    잔여 시간 추정(성공) - 처리 속도로 선형 추정

    입력 데이터
        - total 10, indexed 5, 임베딩 시작 10초 전(속도 0.5청크/s)

    예상 출력 데이터
        - 남은 5청크 → 10초
    """
    response = _response(total_chunks=10, indexed_chunks=5, started_seconds_ago=10)

    assert response.estimated_seconds_remaining == 10


@pytest.mark.parametrize(
    "started_seconds_ago", [0, 10, None], ids=["just_started", "running", "not_started"]
)
def test_model_dump_success_with_embedding_started_at_excluded(started_seconds_ago):
    """
    응답 직렬화(성공) - 계산용 내부 필드 embedding_started_at 미노출

    입력 데이터
        - embedding_started_at = 현재 / 10초 전 / None

    예상 출력 데이터
        - model_dump() 결과에 embedding_started_at 키 없음
    """
    response = _response(
        total_chunks=10, indexed_chunks=5, started_seconds_ago=started_seconds_ago
    )

    assert "embedding_started_at" not in response.model_dump()
