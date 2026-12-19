# Copyright 2025 The OpenJarvis Authors. Apache-2.0, see third_party/openjarvis/LICENSE.
# Modified for JARVIS notes. Use only the portable Python policy.
"""File sensitivity policy — block access to secrets, credentials, and keys."""

from __future__ import annotations

from pathlib import Path
from typing import Iterator, Union

DEFAULT_SENSITIVE_PATTERNS: frozenset[str] = frozenset(
    {
        ".env",
        ".env.*",
        "*.env",
        ".secret",
        "*.secrets",
        "credentials.*",
        "*.pem",
        "*.key",
        "*.p12",
        "*.pfx",
        "*.jks",
        "id_rsa",
        "id_ed25519",
        "id_ecdsa",
        "id_dsa",
        "id_ecdsa_sk",
        "id_ed25519_sk",
        "*.kdbx",
        ".npmrc",
        ".pypirc",
        ".htpasswd",
        ".pgpass",
        ".netrc",
        ".git-credentials",
        "credentials",
        "shadow",
        "gshadow",
        "pass.txt",
        "password.txt",
        "passwords.txt",
    }
)


def is_sensitive_file(path: Union[str, Path]) -> bool:
    """Return ``True`` if *path* matches a sensitive file pattern.

    Checks the original path, symlink targets, and resolved path against
    ``DEFAULT_SENSITIVE_PATTERNS``. A symlink must not bypass the policy by
    hiding a sensitive name anywhere in its chain.
    """
    return any(_is_sensitive_file_py(str(candidate)) for candidate in _paths_for_policy(Path(path)))


def _paths_for_policy(path: Path) -> Iterator[Path]:
    """Keep sensitive names that full resolution would discard."""
    yield path
    candidate = path
    for _ in range(40):
        try:
            target = candidate.readlink()
        except OSError:
            break
        candidate = target if target.is_absolute() else candidate.parent / target
        yield candidate

    try:
        # Also resolve symlinks in parent directories and normalize the target.
        yield path.resolve(strict=False)
    except (OSError, RuntimeError):
        # Missing files and loops retain the checks above. The filesystem
        # operation will report its own error when a path is not usable.
        return


def _is_sensitive_file_py(path_str: str) -> bool:
    """Pure-Python fallback for sensitive file detection."""
    import fnmatch

    # Compare case-insensitively: on macOS and Windows ".ENV" or "Id_Rsa" name
    # the same file as ".env" / "id_rsa". The patterns are all lowercase.
    p = Path(path_str)
    name = p.name.lower()
    # Match both the literal name and its Win32-compatible basename. NTFS
    # streams and trailing dots/spaces must not hide a credential filename.
    alias = name.partition(":")[0].rstrip(" .")
    full = str(p).lower()
    for pattern in DEFAULT_SENSITIVE_PATTERNS:
        if any(fnmatch.fnmatchcase(value, pattern) for value in (name, alias, full)):
            return True
    return False
