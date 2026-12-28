"""읽기만 하는 입출력: Langfuse 관찰 조회(GET)와 측정 파일. 해석은 model.py가 합니다."""

import json
import threading
import time
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from pathlib import Path

import model

PAGE_SIZE, MAX_PAGES = 1000, 10
CACHE_SECONDS = 60


class RateLimited(Exception):
    def __init__(self, seconds: int):
        super().__init__(seconds)
        self.seconds = seconds


def retry_after(value: str) -> int:
    """Retry-After의 초 또는 HTTP 날짜를 초로 바꿉니다. 읽을 수 없으면 60초입니다."""
    if value.isdigit():
        return int(value)
    try:
        return max(1, int((parsedate_to_datetime(value) - datetime.now(UTC)).total_seconds()))
    except (TypeError, ValueError):
        return 60


class Langfuse:
    """observations API 읽기. 성공한 조회는 60초 동안 다시 쓰고, 429를 받으면 Retry-After 동안 다시 부르지 않습니다."""

    def __init__(self, client_factory, *, clock=time.monotonic):
        self._client_factory = client_factory
        self._clock = clock
        self._blocked_until = 0.0
        self._lock = threading.Lock()
        self._cache: dict[tuple[int, str | None], tuple[float, tuple[list[dict], bool]]] = {}

    def _check(self) -> None:
        if (wait := self._blocked_until - self._clock()) > 0:
            raise RateLimited(int(wait) + 1)

    def _block(self, seconds: int) -> None:
        with self._lock:
            self._blocked_until = max(self._blocked_until, self._clock() + seconds)

    def rows(self, hours: int, trace_id: str | None = None) -> tuple[list[dict], bool]:
        """(관찰 목록, 상한 때문에 잘렸는지)."""
        key, now = (hours, trace_id), self._clock()
        with self._lock:
            self._cache = {k: v for k, v in self._cache.items() if now - v[0] < CACHE_SECONDS}
            if key in self._cache:
                return self._cache[key][1]
        result = self._fetch(hours, trace_id)
        with self._lock:
            self._cache[key] = (now, result)
        return result

    def _fetch(self, hours: int, trace_id: str | None) -> tuple[list[dict], bool]:
        since = datetime.now(UTC) - timedelta(hours=hours)
        params = {"fromStartTime": since.strftime("%Y-%m-%dT%H:%M:%SZ"), "limit": PAGE_SIZE, "fields": "core,basic,io,metadata"}
        if trace_id:
            params["traceId"] = trace_id
        rows: list[dict] = []
        with self._client_factory() as client:
            for _ in range(MAX_PAGES):
                self._check()
                response = client.get("/api/public/v2/observations", params=params)
                if response.status_code == 429:
                    seconds = retry_after(response.headers.get("Retry-After", ""))
                    self._block(seconds)
                    raise RateLimited(seconds)
                response.raise_for_status()
                body = response.json()
                rows += body.get("data", [])
                cursor = (body.get("meta") or {}).get("cursor")
                if not cursor:
                    return rows, False
                params = {**params, "cursor": cursor}
        return rows, True


def read_batches(folder: Path) -> tuple[list[model.Batch], list[str]]:
    """측정 묶음(폴더마다 manifest.json과 live.json)을 측정 시각 순으로 읽습니다. 읽지 못한 폴더 이름도 돌려줍니다."""
    batches, broken = [], []
    for manifest in sorted(folder.glob("*/manifest.json")):
        try:
            info = json.loads(manifest.read_text(encoding="utf-8"))
            rows = json.loads((manifest.parent / "live.json").read_text(encoding="utf-8"))
            batches.append(model.batch(info, rows))
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            broken.append(manifest.parent.name)
    return sorted(batches, key=lambda b: b.measured_at), broken


def read_report(path: Path) -> str | None:
    """LLM 판단 자료(JSON)를 글자 그대로 읽습니다. 없거나 깨졌으면 None입니다."""
    try:
        text = path.read_text(encoding="utf-8")
        json.loads(text)
    except (OSError, ValueError):
        return None
    return text


def read_expected(folder: Path) -> tuple[dict[str, list[model.Expected]], list[str]]:
    """예상 대답(*.jsonl)을 질문별로 묶습니다. 사람이 확인한 것이 앞에 옵니다. 읽지 못한 파일 이름도 돌려줍니다."""
    answers: dict[str, list[model.Expected]] = {}
    broken = []
    for path in sorted(folder.glob("*.jsonl")):
        try:
            rows = [model.expected(json.loads(line)) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            broken.append(path.name)
            continue
        for row in rows:
            answers.setdefault(row.question, []).append(row)
    for found in answers.values():
        found.sort(key=lambda e: not e.reviewed)
    return answers, broken
