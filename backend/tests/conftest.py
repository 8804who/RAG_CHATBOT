import pytest

from models import User


@pytest.fixture
def requester() -> User:
    """
    요청자(로그인 사용자) 대역 생성

    Returns:
        User: id = 1, 이메일 a@b.com 인 사용자
    """
    return User(id=1, google_sub="sub", email="a@b.com")
