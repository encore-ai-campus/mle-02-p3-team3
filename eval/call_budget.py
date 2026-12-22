"""정식 측정이 OpenAI에 보내는 요청 수를 세고, 상한을 넘기기 전에 멈춥니다.

OpenAI SDK의 기본 전송(httpx2)의 send를 측정하는 동안만 감쌉니다. 호출하는 코드가 어디 있든(shared/llm.py, RAGAS 판정,
레일) api.openai.com으로 나가는 요청은 모두 지납니다. shared/는 고치지 않습니다.

- 논리 호출: 재시도가 아닌 요청(SDK가 붙이는 x-stainless-retry-count가 0이거나 없음). 상한은 이 값에 겁니다.
- 실제 요청: 재시도를 포함한 전체. 상한에는 쓰지 않고 보고서에 따로 남깁니다.

상한을 넘는 요청은 보내기 전에 CallLimit을 냅니다. CallLimit은 Exception이 아니라서 문항별 오류를 삼키는 `except Exception`에
먹히지 않고 실행기까지 올라갑니다. 센 값이 0이거나 RAGAS가 센 호출보다 적으면 check_consistency가 실패로 알립니다
(전송 경로가 바뀌어 조용히 0으로 세는 것을 막기 위함).
"""

import threading
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field

import httpx2

OPENAI_HOST = "api.openai.com"
RETRY_HEADER = "x-stainless-retry-count"
DEFAULT_LIMIT = 1500
MAX_ATTEMPTS = 3  # SDK 기본 재시도 2회 + 최초 1회. 재시도 헤더를 위조해도 실제 요청은 상한 x 이 값을 넘지 못합니다


class CallLimit(BaseException):
    """논리 호출 상한에 닿았습니다. Exception이 아니어야 문항별 오류 처리기(except Exception)가 삼키지 못합니다."""


@dataclass
class CallBudget:
    """논리 호출 상한과 지금까지 센 값. 여러 스레드가 함께 부르므로 잠금 아래에서만 바꿉니다."""

    limit: int = DEFAULT_LIMIT
    logical: int = 0
    requests: int = 0
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def reserve(self, retry_count: int) -> None:
        """요청 하나를 센다. 재시도가 아닌 요청이 상한을 넘기면 세지 않고 CallLimit을 낸다."""
        with self._lock:
            if self.requests >= self.limit * MAX_ATTEMPTS:
                raise CallLimit(f"실제 요청 수가 상한 {self.limit}회 x {MAX_ATTEMPTS}에 닿았습니다")
            if retry_count == 0:
                if self.logical >= self.limit:
                    raise CallLimit(f"논리 호출 상한 {self.limit}회에 닿았습니다")
                self.logical += 1
            self.requests += 1

    def as_dict(self) -> dict:
        return {"limit": self.limit, "logical": self.logical, "requests": self.requests}


def _retry_count(request: httpx2.Request) -> int:
    try:
        return int(request.headers.get(RETRY_HEADER, "0"))
    except ValueError:
        return 0


def _is_openai(request: httpx2.Request) -> bool:
    return request.url.host == OPENAI_HOST


@contextmanager
def counting(budget: CallBudget) -> Iterator[CallBudget]:
    """블록 안에서만 httpx2의 send를 감싼다. 나올 때(예외 포함) 원래대로 되돌린다."""
    original_sync = httpx2.Client.send
    original_async = httpx2.AsyncClient.send

    def send(self, request, *args, **kwargs):
        if _is_openai(request):
            budget.reserve(_retry_count(request))
        return original_sync(self, request, *args, **kwargs)

    async def asend(self, request, *args, **kwargs):
        if _is_openai(request):
            budget.reserve(_retry_count(request))
        return await original_async(self, request, *args, **kwargs)

    httpx2.Client.send = send
    httpx2.AsyncClient.send = asend
    try:
        yield budget
    finally:
        httpx2.Client.send = original_sync
        httpx2.AsyncClient.send = original_async


def check_consistency(budget: CallBudget, ragas_calls: Mapping[str, int]) -> str | None:
    """센 논리 호출이 RAGAS가 센 호출(create 횟수)보다 적으면 문제 문구를, 맞으면 None을 돌려준다."""
    expected = sum(ragas_calls.values())
    if expected and budget.logical < expected:
        return (
            f"호출 수가 맞지 않습니다: 전송 단계에서 센 논리 호출 {budget.logical}회 < RAGAS가 센 호출 {expected}회. "
            "전송 경로가 바뀌어 일부를 세지 못했을 수 있습니다."
        )
    return None
