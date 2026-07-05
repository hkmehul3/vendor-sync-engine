"""
Retry Logic
-------------
Wraps a write call to a vendor system (SAP or Anaplan) with exponential
backoff retries. Both mock systems inject transient failures at a realistic
rate (~15%), so this is genuinely exercised rather than decorative.

Kept deliberately generic (operates on any zero-arg callable) so it wraps
either vendor's upsert() call identically -- the sync engine core doesn't
need to know which system's exception type it's catching.
"""

import time


class RetryExhaustedError(Exception):
    """Raised when all retry attempts fail."""
    def __init__(self, attempts: int, last_error: Exception):
        self.attempts = attempts
        self.last_error = last_error
        super().__init__(f"Failed after {attempts} attempts. Last error: {last_error}")


def with_retries(fn, max_attempts: int = 4, base_delay: float = 0.05,
                  retryable_exceptions: tuple = (Exception,)):
    """
    Calls fn() with exponential backoff on retryable_exceptions.
    Returns (result, attempts_used) on success.
    Raises RetryExhaustedError if all attempts fail.
    """
    last_error = None
    for attempt in range(1, max_attempts + 1):
        try:
            result = fn()
            return result, attempt
        except retryable_exceptions as e:
            last_error = e
            if attempt < max_attempts:
                delay = base_delay * (2 ** (attempt - 1))
                time.sleep(delay)
    raise RetryExhaustedError(max_attempts, last_error)
