"""Windows Hello (fingerprint / face / PIN) unlocking.

Everything here fails safe: if Windows Hello isn't installed, isn't set up, or
anything goes wrong, the functions just report "not available" or "not verified"
and AppLock falls back to the password.
"""
import asyncio
import logging

log = logging.getLogger("applock")

try:
    from winrt.windows.security.credentials.ui import (
        UserConsentVerifier, UserConsentVerifierAvailability, UserConsentVerificationResult)
    _AVAILABLE = UserConsentVerifierAvailability.AVAILABLE
    _VERIFIED = UserConsentVerificationResult.VERIFIED
    _imported = True
except Exception:  # the WinRT packages aren't present
    _imported = False


def available():
    """True if Windows Hello is set up and ready to use on this PC."""
    if not _imported:
        return False
    try:
        return asyncio.run(UserConsentVerifier.check_availability_async()) == _AVAILABLE
    except Exception:
        log.exception("Couldn't check Windows Hello availability")
        return False


def verify(message):
    """Shows the Windows Hello prompt. Returns True only if the person passed it."""
    if not _imported:
        return False
    try:
        return asyncio.run(UserConsentVerifier.request_verification_async(message)) == _VERIFIED
    except Exception:
        log.exception("Windows Hello verification failed")
        return False
