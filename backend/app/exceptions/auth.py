from fastapi import status

from exceptions.base import AppException


class EmailNotVerifiedError(AppException):
    """
    구글 계정 이메일이 인증되지 않은 경우(email_verified가 True가 아님)
    """

    status_code = status.HTTP_403_FORBIDDEN
    response_message = "이메일 인증이 완료된 구글 계정으로만 로그인할 수 있습니다."
