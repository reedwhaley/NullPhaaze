# Resolve the named property through the generated decoder and edit only its observed span.
# Whole-object rebuilding could add absent defaults or change unrelated encodings. Boundary
# names here: FieldStream, preserved_legacy_enums, prepare_readers, decode_fields,
# RdsEvaluator.
"""Resolve concrete property spans through the pinned generated RDS readers.

I keep the original encoding and change only the named field span. Rebuilding
the whole typed object would insert defaults and canonicalize unrelated fields.
These decoder hooks are private API, so the corrected RDS pin is required.
"""

import inspect
import io
import struct
import sys
import dataclasses
import threading
from contextlib import contextmanager
from collections import Counter
from dataclasses import replace
from types import SimpleNamespace
from retro_data_structures.game_check import Game
from retro_data_structures.properties import get_game_object
from retro_data_structures.formats.script_layer import SCLY
from retro_data_structures.formats.script_object import (
    ScriptInstanceRaw,
    InstanceId,
    Connection,
)
from retro_data_structures.enums.helper import STATE_PER_GAME, MESSAGE_PER_GAME
from retro_data_structures.properties.base_property import BaseProperty
from .rule_values import selected, Evaluator
from .binary import FormatError
from typing import Generator, Type, Set, List, Dict, Any, Tuple

GAME = Game.CORRUPTION


# NOTE : I'm having trouble figuring out what this class is supposed to be
# On one hand, it contains a list of fields extracted from bytes, intended as a, well, stream of fields
# On the other, it extends BytesIO and can still read any amount of bytes from the stream like its super class
class FieldStream(io.BytesIO):
    """Observe only schema decoder header reads, never search arbitrary payloads."""

    def __init__(self, data : bytes) -> None:
        super().__init__(data)
        self.fields : List[Dict[str, Any]] = []

    def read(self, size : int | None = -1) -> bytes:
        """Reads data as a byte stream would. If reading 6 bytes, attempt to add valid field to the list"""
        start = self.tell()
        value = super().read(size)

        # NOTE : If the purpose of this class is to stream Fields instead of bytes,
        # The size of 6 should be enforced, with the `size` argument describing how many Fields are read
        # instead of bytes. Raise an exception if you read an amount of bytes non-divisible by 6
        if size == 6 and len(value) == 6:
            # NOTE : I am not familiar with Python's `inspect` library, but from what I've seen,
            # it seems to enable meta-programming capabilities for introspecting on running code.
            # That seems very complicated and dangerous just for checking the result of a read.
            # Isn't there a simpler way to get what we want here? Heck, I can't even tell what 
            # we want from this code
            # NOTE : We also need to account for the case when `currentframe` returns `None`, unlikely as it may be
            frame = inspect.currentframe().f_back
            decoders = frame.f_globals.get("_property_decoder", {})

            if frame.f_code.co_name in ("from_stream", "_fast_decode"):
                identity, length = struct.unpack(">IH", value)

                if identity in decoders:
                    name, _ = decoders[identity]
                    self.fields.append(
                        # NOTE : Again, this should probably be a defined class rather than a dict
                        dict(
                            id=identity,
                            start=start + 6,
                            end=start + 6 + length,
                            name=name,
                            schema=frame.f_globals["__name__"],
                        )
                    )
        return value


# NOTE : Again, I don't understand what this is trying to do : a generator that yields no value seems counterintuitive ?
# On top of that, it seems it also has the side-effect of dynamically adding methods to classes, which is dangerous
@contextmanager
def preserved_legacy_enums(kind : str) -> Generator:
    # These two exact legacy encodings are retained as unnamed values. No
    # runtime meaning or replacement item is inferred for either encoding.
    if kind not in ("CRLY", "PCKP"):
        yield
        return
    from retro_data_structures.enums.corruption import PlayerItemEnum
    from retro_data_structures.properties.corruption.archetypes.ConditionalTest import (
        AmountOrCapacity,
    )

    changes = []
    try:
        for cls, allowed in (
            # NOTE : What do those numbers mean ?
            (
                PlayerItemEnum,
                {1462373658} if kind == "CRLY" else {0xFFFFFFFF},
            ),
            (AmountOrCapacity, {0xFFFFFFFF}),
        ):
            previous = cls.__dict__.get("_missing_")
            changes.append((cls, previous))

            def missing(enum_cls : Type, value : int, allowed : Set[int] = allowed):
                if value not in allowed:
                    return None
                result = int.__new__(enum_cls, value)
                result._name_ = f"PreservedUnknown_{value:08X}"
                result._value_ = value
                return result

            # NOTE : Dynamically assigning methods to a class is not type sound
            cls._missing_ = classmethod(missing)
        yield
    finally:
        for cls, previous in changes:
            if previous is None:
                delattr(cls, "_missing_")
            else:
                cls._missing_ = previous


# NOTE : I noticed lower that we use locks for multi-threading. 
# Mutable global variables and concurrency don't tend to go together very well
_prepared : Set[type[BaseProperty]] = set()


def prepare_readers(cls : type[BaseProperty]) -> None:
    if cls in _prepared:
        return
    _prepared.add(cls)

    # The generated slow path verifies the same headers and sizes and exposes
    # field boundaries. Packed fast readers can read many headers in one call.
    for name, module in list(sys.modules.items()):
        if not name.startswith("retro_data_structures.properties."):
            continue

        for value in list(vars(module).values()):
            if (
                isinstance(value, type)
                and dataclasses.is_dataclass(value)
                and "_fast_decode" in vars(value)
            ):
                value._fast_decode = classmethod(lambda cls, *args, **kwargs: None)


# NOTE : I didn't know we were already doing concurrent operations
_decoder_lock = threading.RLock()


# NOTE : The `kind` argument doesn't give enough info on what is actually expected : maybe `fourcc` is better ?
def _decode_fields(kind : str, data : bytes) -> Tuple[Any, List[Dict[str, Any]]]:
    cls : type[BaseProperty] = get_game_object(GAME, kind)
    prepare_readers(cls)
    stream = FieldStream(data)

    # Construct value while fetching fields 
    with preserved_legacy_enums(kind):
        value = cls.from_stream(stream, GAME, len(data))

    # Check if we've read the whole data
    if stream.tell() != len(data):
        raise FormatError(f"{kind}: trailing undecoded property bytes")

    for field in stream.fields:
        # Check coherence between ends of data
        if field["end"] > len(data):
            raise FormatError("Schema field exceeds object")

        parents = [
            p["name"]
            for p in stream.fields
            if p["start"] < field["start"] and p["end"] >= field["end"]
        ]

        field["path"] = ".".join(parents + [field["name"]])

    return value, stream.fields


def decode_fields(kind : str, data : bytes) -> Tuple[Any, List[Dict[str, Any]]]:
    # Enum preservation is scoped to the exact legacy sentinels. Serialize
    # these reads so another export cannot observe a temporary enum override.

    # NOTE : Why are we read-locking... something here ? Do we run other threads that could cause race-conditions ?
    with _decoder_lock:
        try:
            return _decode_fields(kind, data)
        except struct.error as error:
            raise FormatError(f'{kind}: truncated generated property record') from error


class RdsEvaluator(Evaluator):
    def __init__(self, seed : Any = None) -> None:
        super().__init__(seed)
        self.resolutions : Counter = Counter()
        self.absent : Counter = Counter()

    def properties_for(self, kind : str, data : bytes, operations : List[Dict[str, Any]]) -> bytes:
        # Do nothing if no operation is given
        if not operations:
            return data

        _, fields = decode_fields(kind, data)
        result = bytearray(data)

        for field in sorted(fields, key=lambda f: f["start"]):
            for operation in operations:
                # Ignore mismatched fields and operations
                if field["id"] != int.from_bytes(operation["property_id"], "big"):
                    continue

                # Fetch field value
                start, end = field["start"], field["end"]
                value = self.value(
                    operation["property_value"], bytes(result[start:end])
                )

                # Check field length coherence
                if len(value) > end - start:
                    raise FormatError("Replacement exceeds schema field")

                # Write property
                result[start : start + len(value)] = value
                self.propertyWrites += 1
                self.resolutions[(kind, f"{field['id']:08X}", field["path"])] += 1

        # Count absent fields from listed operations
        for operation in operations:
            identity = int.from_bytes(operation["property_id"], "big")
            if not any(f["id"] == identity for f in fields):
                self.absent[(kind, f"{identity:08X}")] += 1

        # Strictly re-decode the edited object to validate values and framing.
        # NOTE : While understandable, validation should probably be a separate function
        # NOTE : You're converting the same value twice ; save the conversion into a variable and only do it once to optimize the code
        decode_fields(kind, bytes(result))
        return bytes(result)

