#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
# SPDX-License-Identifier: Apache-2.0

"""Compare immutable static bytes with their deliberately configured HTTP response."""

import re
import sys
from pathlib import Path

PLACEHOLDERS = tuple(
    b'<meta name="d0-matomo-site-id" content="unconfigured"' + closing
    for closing in (b" />", b"/>", b">")
)
INJECTED = re.compile(rb'<meta name="d0-matomo-site-id" content="([1-9][0-9]{0,9})"(?: />|/>|>)')


def matches(source: bytes, served: bytes) -> bool:
    """Allow exactly one valid site-ID substitution and no other response changes."""
    placeholders = [placeholder for placeholder in PLACEHOLDERS if placeholder in source]
    if not placeholders:
        return source == served
    if len(placeholders) != 1 or source.count(placeholders[0]) != 1:
        return False
    injections = list(INJECTED.finditer(served))
    if len(injections) != 1 or int(injections[0][1]) > 2147483647:
        return False
    injection = injections[0]
    # Angular preserves, removes, or compacts the source's self-closing slash.
    # Replace only the captured digits so every other byte, including the tag's
    # original closing form, must still match the immutable source exactly.
    normalized = served[: injection.start(1)] + b"unconfigured" + served[injection.end(1) :]
    return normalized == source


def main() -> int:
    if len(sys.argv) != 3:
        print(f"Usage: {sys.argv[0]} SOURCE SERVED", file=sys.stderr)
        return 2
    source, served = (Path(argument).read_bytes() for argument in sys.argv[1:])
    if matches(source, served):
        return 0
    print(
        "Static response differs beyond the declared Matomo site-ID substitution",
        file=sys.stderr,
    )
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
