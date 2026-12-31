# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Ji Dong

"""Per-handle admission and close coordination."""

from collections.abc import Iterator
from contextlib import contextmanager
from threading import Condition


class ChannelLifetime:
    def __init__(self) -> None:
        self._condition = Condition()
        self._closed = False
        self._active = 0

    @contextmanager
    def operation(self) -> Iterator[None]:
        with self._condition:
            if self._closed:
                raise ValueError("channel handle is closed")
            self._active += 1
        try:
            yield
        finally:
            with self._condition:
                self._active -= 1
                self._condition.notify_all()

    def close(self) -> None:
        with self._condition:
            self._closed = True
            while self._active:
                self._condition.wait()
