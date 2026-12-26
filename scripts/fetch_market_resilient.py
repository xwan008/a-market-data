from __future__ import annotations

import time

import fetch_market as base


def fetch_easyquotation_snapshot(provider: str, *, attempts: int = 3) -> dict[str, dict]:
    """Fetch one quote source with bounded retries and normalized timestamps."""
    import easyquotation

    last_error: Exception | None = None
    for attempt in range(1, attempts + 1):
        try:
            q = easyquotation.use(provider)
            return base.parse_market_snapshot(provider, q.market_snapshot(prefix=True))
        except Exception as exc:
            last_error = exc
            if attempt < attempts:
                time.sleep(attempt * 2)

    assert last_error is not None
    raise last_error


def retry_safe_fetch(
    fn,
    label: str,
    *,
    attempts: int = 2,
    delay_seconds: int = 2,
) -> tuple[dict[str, dict], str | None]:
    """Retry transient provider failures while preserving the original fail-closed result."""
    last_error: Exception | None = None
    for attempt in range(1, attempts + 1):
        try:
            return fn(), None
        except Exception as exc:
            last_error = exc
            if attempt < attempts:
                time.sleep(delay_seconds * attempt)

    assert last_error is not None
    return {}, f"{label}:{type(last_error).__name__}:{last_error}"


def install_resilient_adapters() -> None:
    base.fetch_easyquotation_snapshot = fetch_easyquotation_snapshot
    base.fetch_sina_snapshot = lambda: fetch_easyquotation_snapshot("sina", attempts=3)
    base.fetch_tencent_snapshot = lambda: fetch_easyquotation_snapshot("tencent", attempts=3)
    base.safe_fetch = retry_safe_fetch


def main() -> int:
    install_resilient_adapters()
    return base.main()


if __name__ == "__main__":
    raise SystemExit(main())
