"""Store a Kimi API key in the current user's Windows Credential Manager."""

from getpass import getpass
import pywintypes
import win32cred

TARGET = "Codex/Kimi/EnergyPlusPilot/api.moonshot.ai"


def load():
    try:
        value = win32cred.CredRead(TARGET, win32cred.CRED_TYPE_GENERIC, 0)["CredentialBlob"]
    except pywintypes.error as exc:
        if exc.winerror == 1168:
            return None
        raise
    return value.decode("utf-16-le") if isinstance(value, bytes) else value


def save(key):
    if not key or not key.isascii() or any(ch.isspace() for ch in key):
        raise ValueError("Expected an ASCII API key without whitespace")
    win32cred.CredWrite({"Type": win32cred.CRED_TYPE_GENERIC, "TargetName": TARGET,
                         "UserName": "Kimi international API", "CredentialBlob": key.encode("utf-16-le"),
                         "Persist": win32cred.CRED_PERSIST_LOCAL_MACHINE}, 0)
    if load() != key:
        raise RuntimeError("Credential Manager read-back failed")


if __name__ == "__main__" and not load():
    save(getpass("International Kimi API key to save in Windows Credential Manager: ").strip())
