import functools
import logging
import os
import time
from typing import Callable, Tuple, Type

BACKOFF_BASE = int(os.getenv("InstagramBackoffBase", "2"))


def with_retry(
    max_retries: int = 3,
    retryable_exceptions: Tuple[Type[BaseException], ...] = (Exception,),
    retryable_status_codes: Tuple[int, ...] = (),
    abort_status_codes: Tuple[int, ...] = (),
    label: str = "operation",
):
    """
    Decorator that retries a function on failure with exponential backoff.

    The decorated function must return a requests.Response or None.

    Args:
        max_retries: Total number of attempts.
        retryable_exceptions: Exception types that should trigger a retry.
        retryable_status_codes: HTTP status codes that should trigger a retry.
                                If empty, only 200 is treated as success.
        abort_status_codes: HTTP status codes that should abort immediately (no retry).
        label: Human-readable name for logging.
    """
    def decorator(func: Callable):
        @functools.wraps(func)
        def wrapper(*args, **kwargs):
            for attempt in range(max_retries):
                try:
                    response = func(*args, **kwargs)
                    
                    # If no response, retry
                    if response is None:
                        logging.warning(f"{label} returned no response on attempt {attempt + 1}/{max_retries}.")
                        _maybe_wait(attempt, max_retries, label)
                        continue
                    
                    # Check for abort status codes — if found, return immediately
                    if response.status_code in abort_status_codes:
                        logging.error(f"{label} returned abort status {response.status_code} — aborting retries.")
                        return response
                    
                    # If successful (200), return immediately
                    if response.status_code == 200:
                        return response
                    
                    # If retryable status code, retry
                    if response.status_code in retryable_status_codes:
                        logging.warning(f"{label} returned status {response.status_code} on attempt {attempt + 1}/{max_retries}.")
                        _maybe_wait(attempt, max_retries, label)
                        continue
                    
                    # Otherwise, return the response (non-2xx, non-retryable)
                    return response
                    
                except retryable_exceptions as e:
                    if attempt < max_retries - 1:
                        logging.warning(f"{label} raised {type(e).__name__} on attempt {attempt + 1}/{max_retries}: {e}")
                        _maybe_wait(attempt, max_retries, label)
                    else:
                        logging.error(f"{label} failed after {max_retries} attempts: {e}")
                        return None
            
            logging.error(f"{label} exhausted all {max_retries} retries.")
            return None

        return wrapper
    return decorator


def _maybe_wait(attempt: int, max_retries: int, label: str) -> None:
    if attempt < max_retries - 1:
        wait = BACKOFF_BASE ** attempt
        logging.info(f"Retrying {label} in {wait}s...")
        time.sleep(wait)
