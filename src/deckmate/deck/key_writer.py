from __future__ import annotations

from typing import TYPE_CHECKING

from StreamDeck.Devices.StreamDeckMini import StreamDeckMini
from StreamDeck.ProductIDs import USBProductIDs

if TYPE_CHECKING:
    from collections.abc import Mapping

    from StreamDeck.Devices.StreamDeck import StreamDeck

_PART_LENGTH = StreamDeckMini.IMAGE_REPORT_PAYLOAD_LENGTH
_REPORT_LENGTH = StreamDeckMini.IMAGE_REPORT_LENGTH


class KeyWriter:
    def __init__(self, deck: StreamDeck) -> None:
        self._deck = deck
        self._shown: dict[int, bytes] = {}
        self._memory: list[bytes] = []
        self._takes_parts = (
            isinstance(deck, StreamDeckMini)
            and deck.product_id() == USBProductIDs.USB_PID_STREAMDECK_MINI
        )
        self.sent = 0

    def show(self, images: Mapping[int, bytes]) -> None:
        changed = {key: image for key, image in images.items() if self._shown.get(key) != image}
        if self._takes_parts:
            self._send_parts(changed)
        else:
            for key, image in changed.items():
                self._deck.set_key_image(key, image)
        self._shown |= changed
        self.sent += len(changed)

    def _send_parts(self, images: Mapping[int, bytes]) -> None:
        waiting = {key: _parts(image) for key, image in images.items()}
        while waiting:
            missing = {key: self._missing(parts) for key, parts in waiting.items()}
            key = min(missing, key=lambda key: len(missing[key]))
            parts = waiting.pop(key)
            indexes = missing[key] or [0]
            for index in indexes:
                show = index == indexes[-1]
                header = bytes((0x02, 0x01, index, 0, show, key + 1)).ljust(16, b"\0")
                self._deck.device.write((header + parts[index]).ljust(_REPORT_LENGTH, b"\0"))
            self._memory = parts

    def _missing(self, parts: list[bytes]) -> list[int]:
        if len(parts) != len(self._memory):
            return list(range(len(parts)))
        return [index for index, part in enumerate(parts) if part != self._memory[index]]


def _parts(image: bytes) -> list[bytes]:
    return [image[at : at + _PART_LENGTH] for at in range(0, len(image), _PART_LENGTH)]
