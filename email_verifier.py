import re
import asyncio
import aiohttp
import aiodns
import smtplib
import socket
import os
from typing import Tuple

EMAIL_REGEX = r'^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$'

ABSTRACT_API_KEY = os.getenv("ABSTRACT_API_KEY")
ABSTRACT_API_URL = "https://emailvalidation.abstractapi.com/v1/"

# ---------------------------------------------------------------------------
# Format validation (unchanged, used as first gate)
# ---------------------------------------------------------------------------

def is_valid_email_format(email: str) -> bool:
    """Check if email format is valid using regex."""
    if not email or not isinstance(email, str):
        return False
    return bool(re.match(EMAIL_REGEX, email.strip()))


def _format_check(email: str) -> Tuple[bool, str] | None:
    """
    Run all local/format checks.
    Returns a result tuple if a check fails, or None if the email passes
    and should proceed to network verification.
    """
    if not email:
        return False, "no_email"

    email = email.strip().lower()

    if not is_valid_email_format(email):
        return False, "invalid_format"

    if len(email) > 254:
        return False, "too_long"

    if email.count(".") > 3:
        return False, "too_many_dots"

    if email.startswith(".") or email.endswith("."):
        return False, "invalid_format"

    local_part, domain = email.rsplit("@", 1)

    if not local_part or len(local_part) > 64:
        return False, "invalid_local_part"

    if "." not in domain or ".." in domain:
        return False, "invalid_domain"

    return None  # All format checks passed


# ---------------------------------------------------------------------------
# Stage 1 – MX lookup + SMTP RCPT handshake (async)
# ---------------------------------------------------------------------------

async def _get_mx_host(domain: str) -> str | None:
    """Resolve the highest-priority MX record for a domain."""
    try:
        resolver = aiodns.DNSResolver()
        records = await resolver.query(domain, "MX")
        # Sort by priority (lowest = highest priority)
        records.sort(key=lambda r: r.priority)
        return records[0].host
    except Exception:
        return None


async def _smtp_rcpt_check(email: str, mx_host: str, timeout: int = 10) -> Tuple[bool, str]:
    """
    Open an SMTP connection to mx_host and probe the address with RCPT TO.
    Returns (is_valid, method).
    """
    loop = asyncio.get_event_loop()

    def _blocking_smtp():
        try:
            with smtplib.SMTP(timeout=timeout) as smtp:
                smtp.connect(mx_host, 25)
                smtp.helo(socket.getfqdn())
                smtp.mail("verify@example.com")
                code, _ = smtp.rcpt(email)
                if code == 250:
                    return True, "smtp"
                elif code in (550, 551, 552, 553, 554):
                    return False, "smtp_rejected"
                else:
                    # Unexpected code – treat as unknown
                    return None, "smtp_unknown"
        except smtplib.SMTPConnectError:
            return None, "smtp_connect_failed"
        except smtplib.SMTPRecipientsRefused:
            return False, "smtp_rejected"
        except Exception:
            return None, "smtp_error"

    result = await loop.run_in_executor(None, _blocking_smtp)
    return result


async def _verify_mx_smtp(email: str) -> Tuple[bool | None, str]:
    """
    Full MX + SMTP check.
    Returns (True/False/None, method_string).
    None means 'unknown' – caller should fall back to API.
    """
    domain = email.rsplit("@", 1)[1]
    mx_host = await _get_mx_host(domain)

    if mx_host is None:
        return False, "no_mx_record"

    valid, method = await _smtp_rcpt_check(email, mx_host)
    return valid, method


# ---------------------------------------------------------------------------
# Stage 2 – AbstractAPI fallback (async)
# ---------------------------------------------------------------------------

async def _verify_abstract_api(session: aiohttp.ClientSession, email: str) -> Tuple[bool | None, str]:
    """
    Call AbstractAPI email validation.
    Returns (True/False/None, method_string).
    """
    if not ABSTRACT_API_KEY:
        return None, "abstract_api_key_missing"

    try:
        async with session.get(
            ABSTRACT_API_URL,
            params={"api_key": ABSTRACT_API_KEY, "email": email},
            timeout=aiohttp.ClientTimeout(total=10),
        ) as resp:
            if resp.status != 200:
                return None, f"abstract_api_http_{resp.status}"

            data = await resp.json()

            deliverability   = data.get("deliverability", "")
            is_valid_format  = data.get("is_valid_format",    {}).get("value", False)
            is_mx_found      = data.get("is_mx_found",        {}).get("value", False)
            is_disposable    = data.get("is_disposable_email",{}).get("value", False)

            if not is_valid_format or not is_mx_found or is_disposable:
                return False, "abstract_api_invalid"

            if deliverability == "DELIVERABLE":
                return True, "abstract_api"
            elif deliverability == "UNDELIVERABLE":
                return False, "abstract_api_undeliverable"
            else:
                return None, "abstract_api_unknown"

    except Exception as e:
        return None, f"abstract_api_error"


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

async def verify_email_async(
    email: str,
    session: aiohttp.ClientSession | None = None,
) -> Tuple[bool, str]:
    """
    Full async verification pipeline:
      1. Local format checks  → immediate reject if malformed
      2. MX + SMTP handshake  → definitive answer when possible
      3. AbstractAPI fallback → only when SMTP result is inconclusive

    Returns (is_valid: bool, method: str).
    """
    # Stage 0 – format
    format_result = _format_check(email)
    if format_result is not None:
        return format_result  # (False, reason)

    email = email.strip().lower()

    # Stage 1 – MX + SMTP
    valid, method = await _verify_mx_smtp(email)

    if valid is not None:          # True or False → conclusive
        return bool(valid), method

    # Stage 2 – AbstractAPI (only when SMTP was inconclusive)
    _own_session = session is None
    if _own_session:
        session = aiohttp.ClientSession()

    try:
        valid, method = await _verify_abstract_api(session, email)
    finally:
        if _own_session:
            await session.close()

    # If the API was also inconclusive, default to False (conservative)
    if valid is None:
        return False, f"unknown_fallback({method})"

    return bool(valid), method


def verify_email(email: str) -> Tuple[bool, str]:
    """
    Synchronous wrapper around verify_email_async.
    Safe to call from non-async code.
    """
    try:
        loop = asyncio.get_event_loop()
        if loop.is_running():
            # Already inside an event loop (e.g. Jupyter, some frameworks)
            import concurrent.futures
            with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
                future = pool.submit(asyncio.run, verify_email_async(email))
                return future.result()
        else:
            return loop.run_until_complete(verify_email_async(email))
    except RuntimeError:
        return asyncio.run(verify_email_async(email))


async def batch_verify_emails(
    emails: list,
    max_concurrent: int = 10,
) -> dict:
    """
    Verify multiple emails concurrently.
    Reuses a single aiohttp session across all requests.
    Returns dict mapping email -> (is_valid: bool, method: str).
    """
    results = {}
    semaphore = asyncio.Semaphore(max_concurrent)

    async with aiohttp.ClientSession() as session:

        async def verify_one(email: str):
            async with semaphore:
                is_valid, method = await verify_email_async(email, session=session)
                results[email] = (is_valid, method)

        tasks = [verify_one(e) for e in emails if e]
        await asyncio.gather(*tasks)

    return results