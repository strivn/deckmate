from __future__ import annotations

from collections.abc import Callable

import pytest
from StreamDeck.Devices.StreamDeckMini import StreamDeckMini
from StreamDeck.ProductIDs import USBProductIDs

from deckmate.deck.key_writer import KeyWriter
from deckmate.deck.keys import State
from deckmate.deck.pages import render_claude
from deckmate.state import Mode, Status

from ..conftest import FakeMini, make_entry, on_keys

_IMAGE_LENGTH = 54 + 80 * 80 * 3
_PARTS = 20


class _MiniTransport:
    def __init__(self, product_id: int) -> None:
        self._product_id = product_id
        self._memory = bytearray(1008 * 256)
        self.keys: dict[int, bytes] = {}
        self.writes = 0

    def product_id(self) -> int:
        return self._product_id

    def close(self) -> None:
        pass

    def write(self, report: bytes) -> int:
        assert len(report) == 1024
        assert (report[0], report[1], report[3]) == (0x02, 0x01, 0)
        self.writes += 1
        at = report[2] * 1008
        self._memory[at : at + 1008] = report[16:]
        if report[4]:
            self.keys[report[5] - 1] = bytes(self._memory[:_IMAGE_LENGTH])
        return len(report)


def _mini(
    product_id: int = USBProductIDs.USB_PID_STREAMDECK_MINI,
) -> tuple[_MiniTransport, KeyWriter]:
    transport = _MiniTransport(product_id)
    return transport, KeyWriter(StreamDeckMini(transport))  # pyrefly: ignore[bad-argument-type]


def _image(**parts: int) -> bytes:
    image = bytearray(_IMAGE_LENGTH)
    for name, value in parts.items():
        at = int(name[1:]) * 1008
        image[at : at + 100] = bytes([value]) * 100
    return bytes(image)


def _writes(transport: _MiniTransport, act: Callable[[], None]) -> int:
    before = transport.writes
    act()
    return transport.writes - before


def test_a_changed_image_sends_only_its_changed_parts() -> None:
    transport, writer = _mini()
    assert _writes(transport, lambda: writer.show({0: _image()})) == _PARTS
    changed = _image(p3=1, p7=2)
    assert _writes(transport, lambda: writer.show({0: changed})) == 2
    assert transport.keys == {0: changed}


def test_an_image_the_key_already_shows_is_not_sent() -> None:
    transport, writer = _mini()
    writer.show({0: _image(), 1: _image(p1=1)})
    assert _writes(transport, lambda: writer.show({0: _image(), 1: _image(p1=1)})) == 0


def test_the_same_image_on_another_key_takes_one_write() -> None:
    transport, writer = _mini()
    writer.show({0: _image(p3=1)})
    assert _writes(transport, lambda: writer.show({5: _image(p3=1)})) == 1
    assert transport.keys == {0: _image(p3=1), 5: _image(p3=1)}


def test_the_image_nearest_to_the_last_one_goes_first() -> None:
    transport, writer = _mini()
    writer.show({0: _image()})
    near, far = _image(p1=1), _image(p1=1, p2=1, p3=1)
    assert _writes(transport, lambda: writer.show({1: far, 2: near})) == 1 + 2
    assert transport.keys == {0: _image(), 1: far, 2: near}


@pytest.mark.parametrize(
    "product_id",
    [
        USBProductIDs.USB_PID_STREAMDECK_MINI_MK2,
        USBProductIDs.USB_PID_STREAMDECK_MINI_DISCORD,
        USBProductIDs.USB_PID_STREAMDECK_MINI_MK2_MODULE,
    ],
)
def test_a_mini_not_seen_to_keep_its_memory_gets_whole_images(product_id: int) -> None:
    transport, writer = _mini(product_id)
    writer.show({0: _image()})
    assert _writes(transport, lambda: writer.show({0: _image(p3=1)})) == _PARTS


def test_every_key_shows_its_own_image_through_an_animation(deck: FakeMini) -> None:
    transport, writer = _mini()
    long, statuses = "a name that scrolls", list(Status)
    sessions = [
        make_entry(f"s{i}", label_id=long if i % 2 else f"n{i}", status=statuses[i])
        for i in range(6)
    ]
    state = State(mode=Mode.CLAUDE, keys=on_keys(*sessions))
    for frame in range(60):
        images = render_claude(deck, state, frame)
        writer.show(images)
        assert transport.keys == images, frame


def test_six_resting_sessions_with_short_names_take_a_third_of_the_writes(deck: FakeMini) -> None:
    transport, writer = _mini()
    sessions = [make_entry(f"s{i}", label_id=f"n{i}", status=Status.IDLE) for i in range(6)]
    state = State(mode=Mode.CLAUDE, keys=on_keys(*sessions))
    writer.show(render_claude(deck, state, 0))
    before = transport.writes
    for frame in range(1, 43):
        writer.show(render_claude(deck, state, frame))
    assert transport.writes - before < 42 * 6 * _PARTS / 3
