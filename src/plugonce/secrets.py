"""Read and write the operating system's credential store without third-party packages."""
import json
import os
import shutil
import subprocess
import sys

from . import PlugError, paths

SERVICE = "plugonce"


def _check(value: str) -> str:
    if not value or any(ord(c) < 32 or ord(c) > 126 for c in value):
        raise PlugError("a secret must be non-empty, single-line, printable ASCII")
    return value


class MacKeychain:
    """The `security` tool. Values go through stdin, never through the process list."""

    def get(self, name):
        run = subprocess.run(["/usr/bin/security", "find-generic-password", "-s", SERVICE, "-a", name, "-w"],
                             capture_output=True, text=True)
        return run.stdout.rstrip("\n") if run.returncode == 0 else None

    def set(self, name, value):
        quoted = value.replace("\\", "\\\\").replace('"', '\\"')
        line = f'add-generic-password -U -s {SERVICE} -a {name} -w "{quoted}"\n'
        if len(line) > 4000:  # `security -i` silently cuts longer lines, which would store half a key
            raise PlugError("too long for the macOS Keychain tool (about 3900 characters); use { env = .. }")
        subprocess.run(["/usr/bin/security", "-i"], input=line, capture_output=True, text=True)
        if self.get(name) != value:
            raise PlugError("the macOS Keychain did not accept the value (is it locked?)")

    def delete(self, name):
        return subprocess.run(["/usr/bin/security", "delete-generic-password", "-s", SERVICE, "-a", name],
                              capture_output=True).returncode == 0


class SecretService:
    """libsecret's `secret-tool` on Linux."""

    def _run(self, args, **kwargs):
        if not shutil.which("secret-tool"):
            raise PlugError("secret-tool not found (package libsecret-tools). Or use { env = \"VARIABLE\" }.")
        env = dict(os.environ)
        bus = f"/run/user/{os.getuid()}/bus"
        if "DBUS_SESSION_BUS_ADDRESS" not in env and os.path.exists(bus):
            env["DBUS_SESSION_BUS_ADDRESS"] = f"unix:path={bus}"  # some clients strip it
        return subprocess.run(["secret-tool", *args], capture_output=True, text=True, env=env, **kwargs)

    def get(self, name):
        run = self._run(["lookup", "service", SERVICE, "account", name])
        return run.stdout.rstrip("\n") if run.returncode == 0 and run.stdout else None

    def set(self, name, value):
        run = self._run(["store", f"--label={SERVICE} {name}", "service", SERVICE, "account", name], input=value)
        if run.returncode:
            raise PlugError("secret-tool could not store the value: " + run.stderr.strip()[:200])

    def delete(self, name):
        if self.get(name) is None:
            return False
        return self._run(["clear", "service", SERVICE, "account", name]).returncode == 0


class WindowsCredentials:
    """Windows Credential Manager through advapi32."""

    def __init__(self):
        import ctypes
        from ctypes import wintypes

        class CREDENTIAL(ctypes.Structure):
            _fields_ = [("Flags", wintypes.DWORD), ("Type", wintypes.DWORD), ("TargetName", wintypes.LPWSTR),
                        ("Comment", wintypes.LPWSTR), ("LastWritten", wintypes.FILETIME),
                        ("CredentialBlobSize", wintypes.DWORD), ("CredentialBlob", ctypes.POINTER(ctypes.c_byte)),
                        ("Persist", wintypes.DWORD), ("AttributeCount", wintypes.DWORD),
                        ("Attributes", ctypes.c_void_p), ("TargetAlias", wintypes.LPWSTR),
                        ("UserName", wintypes.LPWSTR)]

        self.ctypes, self.CREDENTIAL = ctypes, CREDENTIAL
        self.api = ctypes.WinDLL("advapi32", use_last_error=True)
        pointer = ctypes.POINTER(CREDENTIAL)
        self.api.CredReadW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(pointer)]
        self.api.CredWriteW.argtypes = [pointer, wintypes.DWORD]
        self.api.CredDeleteW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD]
        self.api.CredFree.argtypes = [ctypes.c_void_p]

    def get(self, name):
        found = self.ctypes.POINTER(self.CREDENTIAL)()
        if not self.api.CredReadW(f"{SERVICE}:{name}", 1, 0, self.ctypes.byref(found)):
            return None
        try:
            blob = self.ctypes.string_at(found.contents.CredentialBlob, found.contents.CredentialBlobSize)
            return blob.decode("utf-16-le")
        finally:
            self.api.CredFree(found)

    def set(self, name, value):
        data = value.encode("utf-16-le")
        blob = (self.ctypes.c_byte * len(data)).from_buffer_copy(data)
        credential = self.CREDENTIAL(Type=1, TargetName=f"{SERVICE}:{name}", UserName=name, Persist=2,
                                     CredentialBlobSize=len(data), CredentialBlob=blob)
        if not self.api.CredWriteW(self.ctypes.byref(credential), 0):
            raise PlugError(f"Credential Manager refused the value (error {self.ctypes.get_last_error()})")

    def delete(self, name):
        return bool(self.api.CredDeleteW(f"{SERVICE}:{name}", 1, 0))


class TestStore:
    """A JSON file inside the test sandbox. Refused outside test mode."""

    def __init__(self, path):
        self.path = paths.guard(path)

    def _load(self):
        if not os.path.exists(self.path):
            return {}
        with open(self.path, encoding="utf-8") as handle:
            return json.load(handle)

    def _save(self, data):
        with open(self.path, "w", encoding="utf-8") as handle:
            json.dump(data, handle)

    def get(self, name):
        return self._load().get(name)

    def set(self, name, value):
        self._save({**self._load(), name: value})

    def delete(self, name):
        data = self._load()
        found = data.pop(name, None) is not None
        self._save(data)
        return found


def backend():
    if os.environ.get("PLUGONCE_TEST"):
        from pathlib import Path

        return TestStore(Path(os.environ.get("PLUGONCE_TEST_KEYCHAIN", paths.home() / ".test-keychain.json")))
    if sys.platform == "darwin":
        return MacKeychain()
    if sys.platform == "win32":
        return WindowsCredentials()
    return SecretService()


def get(name: str) -> str | None:
    return backend().get(name)


def put(name: str, value: str) -> None:
    backend().set(name, _check(value))


def delete(name: str) -> bool:
    return backend().delete(name)


def resolve(ref) -> str:
    value = os.environ.get(ref.name) if ref.kind == "env" else get(ref.name)
    if not value:
        where = "environment variable" if ref.kind == "env" else "keychain entry"
        hint = "" if ref.kind == "env" else f" Run `plugonce secret set {ref.name}`."
        raise PlugError(f"{where} '{ref.name}' is not set.{hint}")
    return ref.prefix + value
