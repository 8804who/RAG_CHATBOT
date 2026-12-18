from unittest.mock import patch

import pytest
from psycopg.conninfo import conninfo_to_dict

from dependencies.clients import checkpointer_conninfo


@pytest.mark.parametrize(
    "password",
    ["secret", "p@ss/w#rd%40 x", "it's a \\ pw"],
    ids=["plain_password", "special_char_password", "quote_and_backslash_password"],
)
def test_checkpointer_conninfo_success_with_password_preserved(password):
    """
    체크포인터 접속 정보 생성(성공) - 비밀번호 원문 보존(CR-012 F8)

    입력 데이터
        - POSTGRES_PASSWORD = "secret" / "p@ss/w#rd%40 x"(URL 예약 문자) / "it's a \\ pw"
        - user = "user", host = "db", port = 5432, dbname = "rag"

    예상 출력 데이터
        - 파싱 결과 password가 원문 그대로, host/port/dbname/user 유지
    """
    with patch.multiple(
        "dependencies.clients.config",
        POSTGRES_USER="user",
        POSTGRES_PASSWORD=password,
        POSTGRES_HOST="db",
        POSTGRES_PORT=5432,
        POSTGRES_DB="rag",
    ):
        parsed = conninfo_to_dict(checkpointer_conninfo())

    assert parsed == {
        "user": "user",
        "password": password,
        "host": "db",
        "port": "5432",
        "dbname": "rag",
    }
