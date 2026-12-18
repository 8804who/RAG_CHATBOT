import asyncio

import pytest

from models import CollectionMeta
from repositories.collection_metadata_repository import CollectionMetadataRepository

_DOCS_META = CollectionMeta(
    collection_name="docs", embedding_model="BAAI/bge-m3", dimension=1024
)


@pytest.fixture
def repo() -> CollectionMetadataRepository:
    """컬렉션 메타 저장소."""
    return CollectionMetadataRepository()


class TestGetCollectionMetadata:
    @pytest.mark.parametrize(
        ("row", "collection_name"),
        [(None, "missing"), (_DOCS_META, "docs")],
        ids=["missing_row", "existing_row"],
    )
    def test_get_collection_metadata_success_with_lookup_result(
        self, repo, db, row, collection_name
    ):
        """
        컬렉션 메타 조회(성공) - 매핑 없음 / 매핑 있음

        입력 데이터
            - collection_name = "missing"(조회 결과 없음) / "docs"(CollectionMeta 1건)

        예상 출력 데이터
            - 예외 없이 None(scalar_one_or_none) / 조회된 CollectionMeta 그대로
        """
        db.execute.return_value.scalar_one_or_none.return_value = row

        result = asyncio.run(repo.get_collection_metadata(db, collection_name))

        assert result is row

    def test_get_collection_metadata_success_with_name_filter(
        self, repo, db, executed_sql
    ):
        """
        컬렉션 메타 조회(성공) - 컬렉션 이름 조건 쿼리

        입력 데이터
            - collection_name = "docs"

        예상 출력 데이터
            - collection_meta.collection_name 조건 SELECT
        """
        asyncio.run(repo.get_collection_metadata(db, "docs"))

        sql = executed_sql(db)
        assert "WHERE collection_meta.collection_name = %(collection_name_1)s" in sql


class TestListAll:
    @pytest.mark.parametrize(
        "metas",
        [
            [
                CollectionMeta(
                    collection_name="docs", embedding_model="m", dimension=1
                ),
                CollectionMeta(collection_name="hr", embedding_model="m", dimension=1),
            ],
            [_DOCS_META],
            [],
        ],
        ids=["multiple_rows", "single_row", "no_rows"],
    )
    def test_list_all_success_with_rows(self, repo, db, metas):
        """
        컬렉션 메타 전체 조회(성공) - 에이전트의 검색 대상 후보 나열용

        입력 데이터
            - 조회 행 2건 / 1건 / 0건

        예상 출력 데이터
            - 조회 행 목록 그대로(없으면 빈 리스트)
        """
        db.execute.return_value.scalars.return_value.all.return_value = metas

        assert asyncio.run(repo.list_all(db)) == metas
