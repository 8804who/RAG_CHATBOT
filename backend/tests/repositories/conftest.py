from collections.abc import Callable
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy.dialects import postgresql
from sqlalchemy.ext.asyncio import AsyncSession


@pytest.fixture
def db() -> AsyncMock:
    """
    DB 세션 대역 생성(AsyncSession spec: add는 동기, commit/refresh/execute는 비동기)

    execute 결과는 db.execute.return_value에 바로 설정한다.

    Returns:
        AsyncMock: AsyncSession 대역
    """
    session = AsyncMock(spec=AsyncSession)
    session.execute.return_value = MagicMock()
    return session


def _compile_last_statement(session: AsyncMock) -> str:
    """
    마지막으로 실행된 문장을 PostgreSQL 방언으로 컴파일

    Parameters:
        session(AsyncMock): execute가 호출된 세션 대역

    Returns:
        str: 컴파일된 SQL 문자열
    """
    statement = session.execute.call_args.args[0]
    return str(statement.compile(dialect=postgresql.dialect()))


@pytest.fixture
def executed_sql() -> Callable[[AsyncMock], str]:
    """
    실행된 SQL 조회 함수 제공

    Returns:
        Callable[[AsyncMock], str]: 세션 대역 → 마지막 실행 SQL
    """
    return _compile_last_statement
