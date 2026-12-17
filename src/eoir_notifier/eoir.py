"""Case lookups against eoir-api."""

from __future__ import annotations

import datetime as dt
import time
from asyncio import sleep
from dataclasses import dataclass, field
from enum import StrEnum

import eoir_api_client
import structlog
from acis_core import nationalities
from acis_core.case import Case
from acis_core.nationalities import UnknownNationalityError
from eoir_api_client import (
    APIError,
    CaseNotFoundError,
    CaseUnavailableError,
    InvalidRequestError,
    NetworkError,
    QuotaExceededError,
    RetryLaterError,
    ServerError,
)

logger = structlog.get_logger()

MAX_ATTEMPTS = 3
# Seconds to spend waiting while eoir-api says to retry later.
# These retries don't count toward MAX_ATTEMPTS.
MAX_RETRY_WAIT = 900
# Shortest wait between those retries
MIN_RETRY_DELAY = 5
# Seconds to waiting while eoir-api is unreachable, e.g. restarting.
MAX_UNREACHABLE_WAIT = 90
UNREACHABLE_DELAY = 5
MAX_REUSE_AGE = dt.timedelta(hours=3)


class LookupStatus(StrEnum):
    OK = "OK"
    NOT_FOUND = "Not found: check A-Number and nationality"
    UNAVAILABLE = "Case unavailable"
    INVALID = "Invalid A-Number or nationality"
    ERROR = "Lookup failed (temporary)"

    @property
    def temporary(self) -> bool:
        """Whether the lookup should simply be tried again on the next run."""
        return self is LookupStatus.ERROR


# Errors that don't need a retry.
_FINAL_STATUSES: dict[type[APIError], LookupStatus] = {
    CaseNotFoundError: LookupStatus.NOT_FOUND,
    CaseUnavailableError: LookupStatus.UNAVAILABLE,
    InvalidRequestError: LookupStatus.INVALID,
}
FINAL_ERRORS = frozenset(_FINAL_STATUSES.values())


def _final_status(error: APIError) -> LookupStatus | None:
    """Map an error to its final status, matching subclasses such as NationalityMismatchError."""
    return next(
        (status for cls, status in _FINAL_STATUSES.items() if isinstance(error, cls)),
        None,
    )


@dataclass(frozen=True)
class CaseResult:
    status: LookupStatus
    # empty unless the lookup succeeded
    case: Case = field(default_factory=Case)

    @property
    def ok(self) -> bool:
        return self.status == LookupStatus.OK


@dataclass
class LookupStats:
    """Tallies lookup attempts and failures for the run summary."""

    # includes those served from the run cache
    n_lookups: int = 0
    n_cached: int = 0
    n_captchas: int = 0
    n_queue_full: int = 0
    n_upstream: int = 0
    n_network: int = 0
    backoff_seconds: float = 0

    def record_failure(self, error: APIError, delay: float = 0) -> None:
        """Tally and log a failed request; `delay` is the wait before its retry."""
        if isinstance(error, NetworkError):
            self.n_network += 1
            message = "request failed"
        elif error.status_code == 503:
            self.n_captchas += 1
            message = "hcaptcha hit"
        elif error.status_code == 429:
            self.n_queue_full += 1
            message = "queue full"
        else:
            self.n_upstream += 1
            message = "upstream error"
        self.backoff_seconds += delay
        logger.warning(message, status_code=error.status_code, delay=delay)


@dataclass
class RunCache:
    """In-memory cache of one run's successful lookups."""

    run_id: int | None = None
    results: dict[tuple[str, str], tuple[dt.datetime, CaseResult]] = field(
        default_factory=dict
    )

    def start(self, run_id: int) -> None:
        # Drop results that are old or from another run
        if run_id != self.run_id:
            self.run_id = run_id
            self.clear()
        oldest = dt.datetime.now(dt.UTC) - MAX_REUSE_AGE
        self.results = {k: v for k, v in self.results.items() if v[0] >= oldest}

    def clear(self) -> None:
        self.results.clear()

    def get(self, a_number: str, nationality: str) -> CaseResult | None:
        key = self._key(a_number, nationality)
        if key and (entry := self.results.get(key)):
            return entry[1]
        return None

    def set(self, a_number: str, nationality: str, result: CaseResult) -> None:
        if key := self._key(a_number, nationality):
            self.results[key] = (dt.datetime.now(dt.UTC), result)

    @staticmethod
    def _key(a_number: str, nationality: str) -> tuple[str, str] | None:
        try:
            return (a_number, nationalities.resolve(nationality).code)
        except UnknownNationalityError:
            return None


def _eoir_api_is_unreachable_error(error: APIError) -> bool:
    return isinstance(error, ServerError) and error.request_id is None


async def lookup(
    client: eoir_api_client.AsyncClient,
    a_number: str,
    nationality: str,
    *,
    stats: LookupStats | None = None,
    cache: RunCache | None = None,
) -> CaseResult:
    """Look up one case, retrying temporary failures."""
    stats = stats or LookupStats()
    stats.n_lookups += 1
    if cache and (cached := cache.get(a_number, nationality)):
        stats.n_cached += 1
        return cached
    waited = 0.0
    unreachable = 0.0
    failures = 0
    while True:
        started = time.monotonic()
        try:
            result = await client.lookup(a_number, nationality)
        except QuotaExceededError as error:
            logger.error("quota exceeded", reset_at=error.quota.reset_at)  # noqa: TRY400
            break
        except RetryLaterError as error:
            delay = max(error.retry_after, MIN_RETRY_DELAY)
            waited += delay
            if waited > MAX_RETRY_WAIT:
                stats.record_failure(error)
                break
            stats.record_failure(error, delay)
            await sleep(delay)
        except (ServerError, NetworkError) as error:
            if (
                _eoir_api_is_unreachable_error(error)
                and unreachable < MAX_UNREACHABLE_WAIT
            ):
                unreachable += UNREACHABLE_DELAY
                stats.record_failure(error, UNREACHABLE_DELAY)
                await sleep(UNREACHABLE_DELAY)
                continue
            failures += 1
            if failures == MAX_ATTEMPTS:
                stats.record_failure(error)
                break
            delay = 2.0 ** (failures - 1)
            stats.record_failure(error, delay)
            await sleep(delay)
        except APIError as error:
            # never log `detail`: a 400 can echo the A-Number
            logger.info(
                "lookup rejected",
                status_code=error.status_code,
                request_id=error.request_id,
            )
            if status := _final_status(error):
                return CaseResult(status=status)
            break
        else:
            logger.info(
                "lookup complete",
                duration=round(time.monotonic() - started, 2),
                request_id=result.request_id,
            )
            found = CaseResult(status=LookupStatus.OK, case=result.case)
            if cache:
                cache.set(a_number, nationality, found)
            return found
    logger.error("lookup failed")
    return CaseResult(status=LookupStatus.ERROR)
