from utils.chunker import chunk_text


def test_chunk_text_success_with_short_text():
    """
    텍스트 청킹(성공) - 단일 윈도우보다 짧은 텍스트

    입력 데이터
        - "hello world", chunk_size = 400, overlap = 80

    예상 출력 데이터
        - ["hello world"](청크 1개)
    """
    assert chunk_text("hello world", chunk_size=400, overlap=80) == ["hello world"]


def test_chunk_text_success_with_overlap():
    """
    텍스트 청킹(성공) - 슬라이딩 윈도우로 나누고 단어가 겹침

    입력 데이터
        - 단어 "0" ~ "9"(10개), chunk_size = 4, overlap = 2(step 2)

    예상 출력 데이터
        - 첫 청크 "0 1 2 3", 둘째 "2 3 4 5", 마지막 청크는 "9"로 끝남
    """
    words = [str(i) for i in range(10)]

    result = chunk_text(" ".join(words), chunk_size=4, overlap=2)

    assert result[0] == "0 1 2 3"
    assert result[1] == "2 3 4 5"
    assert result[-1].split()[-1] == "9"


def test_chunk_text_failed_with_blank_input():
    """
    텍스트 청킹(실패) - 공백만 있는 입력(인제스트 시 EmptyDocumentError로 이어짐)

    입력 데이터
        - "   \\n  "

    예상 출력 데이터
        - [](청크 없음)
    """
    assert chunk_text("   \n  ") == []
