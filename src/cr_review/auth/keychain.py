"""Read secrets from the system keychain.

The official CodeRabbit CLI (Bun-based) stores tokens in the system
keychain under service "@coderabbitai/cli":
  - accessToken
  - refreshToken
  - githubPAT

On macOS this uses the Security framework (SecItemCopyMatching) via
ctypes — calling it from the same process avoids the ACL prompts that
the ``security`` CLI would trigger.

On Linux this uses libsecret (via ``secret-tool`` CLI).
"""

from __future__ import annotations

import functools
import logging
import platform
import subprocess

log = logging.getLogger(__name__)

SERVICE_NAME = "@coderabbitai/cli"


@functools.lru_cache(maxsize=8)
def read_keychain_secret(account: str) -> str:
    """Read a secret from the system keychain.

    Results are cached for the process lifetime so the keychain is
    queried at most once per account name.

    Returns the secret value, or empty string if not found or on error.
    """
    system = platform.system()
    if system == "Darwin":
        return _read_macos_keychain(account)
    if system == "Linux":
        return _read_linux_secret(account)
    log.debug("Unsupported platform for keychain access: %s", system)
    return ""


def _read_macos_keychain(account: str) -> str:
    """Read from macOS Keychain using the Security framework via ctypes.

    Using SecItemCopyMatching directly avoids ACL issues that occur
    when shelling out to the ``security`` CLI tool (which is a
    different binary and gets blocked by the keychain item's ACL).
    """
    try:
        return _secitem_copy_matching(SERVICE_NAME, account)
    except Exception as e:  # noqa: BLE001
        log.debug("macOS keychain lookup failed: %s", e)
        return ""


def _secitem_copy_matching(service: str, account: str) -> str:  # noqa: PLR0915
    """Call SecItemCopyMatching via ctypes to read a generic password."""
    import ctypes  # noqa: PLC0415
    import ctypes.util  # noqa: PLC0415

    # Load frameworks
    sec_path = ctypes.util.find_library("Security")
    cf_path = ctypes.util.find_library("CoreFoundation")
    if not sec_path or not cf_path:
        log.debug("Could not find Security/CoreFoundation frameworks")
        return ""

    sec = ctypes.cdll.LoadLibrary(sec_path)
    cf = ctypes.cdll.LoadLibrary(cf_path)

    # CoreFoundation types
    cf_index = ctypes.c_long
    cf_type_ref = ctypes.c_void_p
    cf_string_ref = ctypes.c_void_p
    cf_data_ref = ctypes.c_void_p
    cf_dict_ref = ctypes.c_void_p
    cf_bool_ref = ctypes.c_void_p

    # CFStringCreateWithCString
    cf.CFStringCreateWithCString.restype = cf_string_ref
    cf.CFStringCreateWithCString.argtypes = [
        ctypes.c_void_p,
        ctypes.c_char_p,
        ctypes.c_uint32,
    ]

    # CFDictionaryCreate
    cf.CFDictionaryCreate.restype = cf_dict_ref
    cf.CFDictionaryCreate.argtypes = [
        ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(ctypes.c_void_p),
        cf_index,
        ctypes.c_void_p,
        ctypes.c_void_p,
    ]

    # CFDataGetLength / CFDataGetBytePtr
    cf.CFDataGetLength.restype = cf_index
    cf.CFDataGetLength.argtypes = [cf_data_ref]
    cf.CFDataGetBytePtr.restype = ctypes.POINTER(ctypes.c_uint8)
    cf.CFDataGetBytePtr.argtypes = [cf_data_ref]

    # CFRelease
    cf.CFRelease.restype = None
    cf.CFRelease.argtypes = [cf_type_ref]

    # SecItemCopyMatching
    sec.SecItemCopyMatching.restype = ctypes.c_int32
    sec.SecItemCopyMatching.argtypes = [cf_dict_ref, ctypes.POINTER(ctypes.c_void_p)]

    k_utf8 = 0x08000100  # kCFStringEncodingUTF8

    def cfstr(s: str) -> ctypes.c_void_p:
        result: ctypes.c_void_p = cf.CFStringCreateWithCString(
            None, s.encode("utf-8"), k_utf8
        )
        return result

    # Security constants (these are CFString pointers exported by the framework)
    k_sec_class = ctypes.c_void_p.in_dll(sec, "kSecClass")
    k_sec_class_generic = ctypes.c_void_p.in_dll(sec, "kSecClassGenericPassword")
    k_sec_attr_service = ctypes.c_void_p.in_dll(sec, "kSecAttrService")
    k_sec_attr_account = ctypes.c_void_p.in_dll(sec, "kSecAttrAccount")
    k_sec_return_data = ctypes.c_void_p.in_dll(sec, "kSecReturnData")
    k_sec_match_limit = ctypes.c_void_p.in_dll(sec, "kSecMatchLimit")
    k_sec_match_limit_one = ctypes.c_void_p.in_dll(sec, "kSecMatchLimitOne")

    # kCFBooleanTrue
    k_cf_boolean_true = cf_bool_ref.in_dll(cf, "kCFBooleanTrue")

    cf_service = cfstr(service)
    cf_account = cfstr(account)

    try:
        # Build query dictionary
        keys = (ctypes.c_void_p * 5)(
            k_sec_class.value,
            k_sec_attr_service.value,
            k_sec_attr_account.value,
            k_sec_return_data.value,
            k_sec_match_limit.value,
        )
        values = (ctypes.c_void_p * 5)(
            k_sec_class_generic.value,
            cf_service,
            cf_account,
            k_cf_boolean_true.value,
            k_sec_match_limit_one.value,
        )

        query = cf.CFDictionaryCreate(
            None,
            keys,
            values,
            5,
            ctypes.cast(cf.kCFTypeDictionaryKeyCallBacks, ctypes.c_void_p)
            if hasattr(cf, "kCFTypeDictionaryKeyCallBacks")
            else None,
            ctypes.cast(cf.kCFTypeDictionaryValueCallBacks, ctypes.c_void_p)
            if hasattr(cf, "kCFTypeDictionaryValueCallBacks")
            else None,
        )

        result = ctypes.c_void_p()
        status = sec.SecItemCopyMatching(query, ctypes.byref(result))

        if query:
            cf.CFRelease(query)

        err_sec_item_not_found = -25300
        if status == err_sec_item_not_found:
            log.debug(
                "macOS keychain: no entry for service=%s account=%s",
                service,
                account,
            )
            return ""
        if status != 0:
            log.debug(
                "macOS keychain: SecItemCopyMatching returned %d "
                "for service=%s account=%s",
                status,
                service,
                account,
            )
            return ""

        # Extract the password data
        data_ref = result.value
        if not data_ref:
            return ""

        length = cf.CFDataGetLength(data_ref)
        data_ptr = cf.CFDataGetBytePtr(data_ref)
        password = ctypes.string_at(data_ptr, length).decode("utf-8")
        cf.CFRelease(data_ref)
        return password

    finally:
        if cf_service:
            cf.CFRelease(cf_service)
        if cf_account:
            cf.CFRelease(cf_account)


def _read_linux_secret(account: str) -> str:
    """Read from Linux secret-service (libsecret) using ``secret-tool``."""
    try:
        _cmd = [
            "secret-tool",
            "lookup",
            "service",
            SERVICE_NAME,
            "account",
            account,
        ]
        result = subprocess.run(  # noqa: S603
            _cmd,
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired) as e:
        log.debug("Linux secret-tool lookup failed: %s", e)
        return ""

    if result.returncode != 0:
        log.debug(
            "secret-tool: no entry for service=%s account=%s",
            SERVICE_NAME,
            account,
        )
        return ""

    return result.stdout.strip()
