from unittest.mock import patch

import pytest

from clients.redis_client import RedisClient


def _redis_kwargs(password: str | None) -> dict:
    """
    설정값으로 RedisClient를 만들 때 redis.Redis에 넘긴 인자 조회

    Parameters:
        password(str | None): REDIS_PASSWORD 설정값

    Returns:
        dict: redis.Redis 생성 키워드 인자
    """
    with (
        patch.multiple(
            "clients.redis_client.config",
            REDIS_HOST="redis",
            REDIS_PORT=6379,
            REDIS_DB=0,
            REDIS_PASSWORD=password,
        ),
        patch("clients.redis_client.redis.Redis") as redis_cls,
    ):
        RedisClient()
    return redis_cls.call_args.kwargs


def test_init_success_with_password_passed():
    """
    Redis 클라이언트 생성(성공) - 비밀번호 설정된 Redis(KI-057)

    입력 데이터
        - REDIS_PASSWORD = "secret"

    예상 출력 데이터
        - redis.Redis(password="secret", host/port/db 유지, decode_responses=True)
    """
    kwargs = _redis_kwargs("secret")

    assert kwargs["password"] == "secret"
    assert (kwargs["host"], kwargs["port"], kwargs["db"]) == ("redis", 6379, 0)
    assert kwargs["decode_responses"] is True


@pytest.mark.parametrize(
    "password", ["", None], ids=["empty_password", "unset_password"]
)
def test_init_success_with_missing_password_as_none(password):
    """
    Redis 클라이언트 생성(성공) - 비밀번호 없는 로컬 Redis

    입력 데이터
        - REDIS_PASSWORD = "" / None

    예상 출력 데이터
        - password=None(AUTH 미전송)
    """
    assert _redis_kwargs(password)["password"] is None
