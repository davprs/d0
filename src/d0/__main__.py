# SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
# SPDX-License-Identifier: Apache-2.0

"""Minimal package entry point; generation is implemented in a later ticket."""

from d0 import __version__


def main() -> int:
    """Report the development build without claiming generator availability."""
    print(f"d0 {__version__} (unsupported development build; generator not implemented)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
