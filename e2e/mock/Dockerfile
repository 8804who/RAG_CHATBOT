# UI E2E용 OpenAI 호환 mock 서버 이미지. 버전은 backend/app/uv.lock과 맞춘다.
FROM python:3.13.18-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1

WORKDIR /app

RUN pip install --no-cache-dir fastapi==0.136.3 uvicorn==0.49.0

COPY mock_llm.py ./

# 비root 실행: 앱 파일은 root 소유·읽기 전용으로 둔다.
RUN useradd --uid 10001 --no-create-home mock
USER 10001

EXPOSE 9100
# __main__ 실행은 127.0.0.1에만 바인딩하므로 컨테이너에서는 0.0.0.0으로 직접 띄운다.
CMD ["uvicorn", "mock_llm:app", "--host", "0.0.0.0", "--port", "9100"]
