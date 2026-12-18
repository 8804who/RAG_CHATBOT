import asyncio
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from models import Chat
from repositories.chat_repository import ChatRepository
from schemes.dto.chat import ChatSummary


@pytest.fixture
def repo() -> ChatRepository:
    """채팅 저장소."""
    return ChatRepository()


class TestCreateChat:
    @pytest.mark.parametrize("owner_id", [1, None], ids=["owner", "no_owner"])
    def test_create_chat_success_with_fixed_model_and_collection(
        self, repo, db, owner_id
    ):
        """
        채팅 생성(성공) - 컬렉션·모델을 고정하고 uuid 기반 id 발급

        입력 데이터
            - collection_name = "docs", chat_model = "gpt-4o-mini", owner_id = 1 / None

        예상 출력 데이터
            - 입력값 그대로인 채팅, id = uuid4().hex(32자)
            - add 1회, commit 1회, refresh 1회
        """
        chat = asyncio.run(
            repo.create_chat(
                db, collection_name="docs", chat_model="gpt-4o-mini", owner_id=owner_id
            )
        )

        assert chat.collection_name == "docs"
        assert chat.chat_model == "gpt-4o-mini"
        assert chat.owner_id == owner_id
        assert len(chat.id) == 32
        db.add.assert_called_once_with(chat)
        db.commit.assert_awaited_once()
        db.refresh.assert_awaited_once_with(chat)

    def test_create_chat_failed_with_commit_error(self, repo, db):
        """
        채팅 생성(실패) - 커밋 실패

        입력 데이터
            - db.commit이 RuntimeError

        예상 출력 데이터
            - RuntimeError 전파, refresh 미호출
        """
        db.commit.side_effect = RuntimeError("db down")

        with pytest.raises(RuntimeError):
            asyncio.run(
                repo.create_chat(
                    db, collection_name="docs", chat_model="gpt-4o-mini", owner_id=1
                )
            )

        db.refresh.assert_not_awaited()


class TestGetChat:
    def test_get_chat_success_with_existing_chat(self, repo, db):
        """
        채팅 조회(성공) - 존재하는 채팅

        입력 데이터
            - chat_id = "c1", 조회 결과 채팅 1건

        예상 출력 데이터
            - 조회된 채팅 그대로 반환
        """
        chat = Chat(id="c1", collection_name="docs", chat_model="gpt-4o-mini")
        db.execute.return_value.scalar_one_or_none.return_value = chat

        assert asyncio.run(repo.get_chat(db, "c1")) is chat

    def test_get_chat_success_with_missing_chat(self, repo, db):
        """
        채팅 조회(성공) - 존재하지 않는 채팅

        입력 데이터
            - chat_id = "missing", 조회 결과 없음

        예상 출력 데이터
            - 예외 대신 None
        """
        db.execute.return_value.scalar_one_or_none.return_value = None

        assert asyncio.run(repo.get_chat(db, "missing")) is None

    def test_get_chat_success_with_id_filter(self, repo, db, executed_sql):
        """
        채팅 조회(성공) - chat id 조건 쿼리

        입력 데이터
            - chat_id = "c1"

        예상 출력 데이터
            - chats.id 조건 SELECT 1회
        """
        asyncio.run(repo.get_chat(db, "c1"))

        assert "WHERE chats.id = %(id_1)s" in executed_sql(db)
        db.execute.assert_awaited_once()


class TestAddTurnMessages:
    @pytest.mark.parametrize(
        "citations", [[{"chunk_id": "c1"}], []], ids=["with_citations", "no_citations"]
    )
    def test_add_turn_messages_success_with_single_commit(self, repo, db, citations):
        """
        턴 메시지 저장(성공) - 사용자 질문 + 답변을 한 트랜잭션으로 저장

        입력 데이터
            - chat_id = "c1", query = "질문", answer = "답변", citations 1건 / 0건

        예상 출력 데이터
            - user → assistant 순서로 2건 add, commit 1회
            - 사용자 메시지 citations None, 답변 citations 유지
        """
        user_message, assistant_message = asyncio.run(
            repo.add_turn_messages(
                db, chat_id="c1", query="질문", answer="답변", citations=citations
            )
        )

        assert (user_message.role, user_message.content) == ("user", "질문")
        assert user_message.citations is None
        assert (assistant_message.role, assistant_message.content) == (
            "assistant",
            "답변",
        )
        assert assistant_message.citations == citations
        db.add_all.assert_called_once_with([user_message, assistant_message])
        db.commit.assert_awaited_once()

    def test_add_turn_messages_failed_with_commit_error(self, repo, db):
        """
        턴 메시지 저장(실패) - 커밋 실패 시 예외 전파(부분 저장 없음)

        입력 데이터
            - db.commit이 RuntimeError

        예상 출력 데이터
            - RuntimeError 전파
        """
        db.commit.side_effect = RuntimeError("db down")

        with pytest.raises(RuntimeError):
            asyncio.run(
                repo.add_turn_messages(
                    db, chat_id="c1", query="질문", answer="답변", citations=[]
                )
            )


class TestListMessages:
    def test_list_messages_success_with_oldest_first_order(self, repo, db):
        """
        채팅 메시지 목록 조회(성공) - 오래된 순(created_at, id) 정렬

        입력 데이터
            - chat_id = "c1", 조회 행 2건

        예상 출력 데이터
            - chat_id 필터 + created_at, id 오름차순 쿼리, 조회 결과 그대로 반환
        """
        rows = [MagicMock(), MagicMock()]
        db.execute.return_value.scalars.return_value.all.return_value = rows

        messages = asyncio.run(repo.list_messages(db, "c1"))

        assert messages == rows
        sql = str(db.execute.call_args.args[0])
        assert "chat_messages.chat_id = :chat_id_1" in sql
        assert "ORDER BY chat_messages.created_at, chat_messages.id" in sql

    def test_list_messages_success_with_empty_chat(self, repo, db):
        """
        채팅 메시지 목록 조회(성공) - 메시지 없는 채팅

        입력 데이터
            - chat_id = "c1", 저장된 메시지 없음

        예상 출력 데이터
            - 빈 리스트
        """
        db.execute.return_value.scalars.return_value.all.return_value = []

        assert asyncio.run(repo.list_messages(db, "c1")) == []

    def test_list_messages_failed_with_query_error(self, repo, db):
        """
        채팅 메시지 목록 조회(실패) - 쿼리 실행 오류

        입력 데이터
            - db.execute가 RuntimeError

        예상 출력 데이터
            - RuntimeError 전파
        """
        db.execute.side_effect = RuntimeError("db down")

        with pytest.raises(RuntimeError):
            asyncio.run(repo.list_messages(db, "c1"))


class TestListChats:
    def test_list_chats_success_with_summary_rows(self, repo, db):
        """
        채팅 목록 조회(성공) - 한 문장으로 요약 행 매핑

        입력 데이터
            - owner_id = 1, limit = 100, 조회 행 1건(첫 질문 미리보기 + 마지막 메시지 시각)

        예상 출력 데이터
            - ChatSummary 1건(행 값 그대로), execute 1회(N+1 없음)
        """
        row = {
            "id": "c1",
            "title": "첫 질문",
            "chat_model": "gpt-4o-mini",
            "collection_name": None,
            "created_at": datetime(2026, 11, 26, 12, 0, tzinfo=UTC),
            "last_message_at": datetime(2026, 11, 27, 9, 0, tzinfo=UTC),
        }
        db.execute.return_value.all.return_value = [SimpleNamespace(**row)]

        chats = asyncio.run(repo.list_chats(db, owner_id=1, limit=100))

        assert chats == [ChatSummary(**row)]
        db.execute.assert_awaited_once()

    def test_list_chats_success_with_owner_filter_order_and_limit(
        self, repo, db, executed_sql
    ):
        """
        채팅 목록 조회(성공) - 소유자 필터·최근 활동순 정렬·상한 적용 쿼리

        입력 데이터
            - owner_id = 7, limit = 100

        예상 출력 데이터
            - owner_id 필터, MAX(created_at) LATERAL 집계, 첫 사용자 메시지 상관 서브쿼리
              (created_at, id 오름차순 1건), COALESCE(last_message_at, created_at) DESC, id 정렬, LIMIT
        """
        db.execute.return_value.all.return_value = []

        asyncio.run(repo.list_chats(db, owner_id=7, limit=100))

        sql = executed_sql(db)
        assert "chats.owner_id = %(owner_id_1)s" in sql
        assert "LATERAL" in sql
        assert "max(chat_messages.created_at)" in sql
        assert "chat_messages_1.role = %(role_1)s" in sql
        assert "ORDER BY chat_messages_1.created_at, chat_messages_1.id" in sql
        assert (
            "ORDER BY coalesce(anon_1.last_message_at, chats.created_at) DESC, chats.id"
            in sql
        )
        assert "LIMIT %(param_1)s" in sql

    def test_list_chats_success_with_no_chats(self, repo, db):
        """
        채팅 목록 조회(성공) - 채팅이 없는 사용자

        입력 데이터
            - owner_id = 1, 조회 행 없음

        예상 출력 데이터
            - 빈 리스트
        """
        db.execute.return_value.all.return_value = []

        assert asyncio.run(repo.list_chats(db, owner_id=1, limit=100)) == []


class TestDeleteChat:
    def test_delete_chat_success_with_single_commit(self, repo, db, executed_sql):
        """
        채팅 삭제(성공) - chats 행 삭제(메시지는 FK CASCADE) 후 커밋

        입력 데이터
            - chat_id = "c1"

        예상 출력 데이터
            - chats.id 조건 DELETE 1회, commit 1회
        """
        asyncio.run(repo.delete_chat(db, "c1"))

        assert executed_sql(db).startswith(
            "DELETE FROM chats WHERE chats.id = %(id_1)s"
        )
        db.commit.assert_awaited_once()

    def test_delete_chat_failed_with_commit_error(self, repo, db):
        """
        채팅 삭제(실패) - 커밋 실패 시 예외 전파

        입력 데이터
            - db.commit이 RuntimeError

        예상 출력 데이터
            - RuntimeError 전파
        """
        db.commit.side_effect = RuntimeError("db down")

        with pytest.raises(RuntimeError):
            asyncio.run(repo.delete_chat(db, "c1"))

    def test_delete_chat_failed_with_query_error(self, repo, db):
        """
        채팅 삭제(실패) - DELETE 실행 오류

        입력 데이터
            - db.execute가 RuntimeError

        예상 출력 데이터
            - RuntimeError 전파, commit 미호출
        """
        db.execute.side_effect = RuntimeError("db down")

        with pytest.raises(RuntimeError):
            asyncio.run(repo.delete_chat(db, "c1"))

        db.commit.assert_not_awaited()
