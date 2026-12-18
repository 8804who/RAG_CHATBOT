from unittest.mock import AsyncMock

import pytest


class FakeSessionFactory:
    """
    호출마다 새 세션(AsyncMock)을 열고 기록하는 async_sessionmaker 대역

    sessions에는 연 순서대로 세션이 쌓이고, open_count는 현재 열린 세션 수다.
    """

    def __init__(self) -> None:
        self.sessions: list[AsyncMock] = []
        self.open_count = 0

    def __call__(self) -> "FakeSessionFactory._Context":
        session = AsyncMock()
        self.sessions.append(session)
        return self._Context(self, session)

    class _Context:
        def __init__(self, factory: "FakeSessionFactory", session: AsyncMock) -> None:
            self._factory = factory
            self._session = session

        async def __aenter__(self) -> AsyncMock:
            self._factory.open_count += 1
            return self._session

        async def __aexit__(self, *exc_info: object) -> None:
            self._factory.open_count -= 1


@pytest.fixture
def session_factory() -> FakeSessionFactory:
    """
    도구·오케스트레이터용 세션 팩토리 대역 생성

    Returns:
        FakeSessionFactory: 연 세션과 열린 세션 수를 기록하는 팩토리
    """
    return FakeSessionFactory()
