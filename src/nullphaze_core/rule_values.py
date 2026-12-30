# Selector/value evaluation stays independent of archive I/O. The same declared rule must
# resolve the same bounded value before a script record is touched. Boundary names here:
# pack, selected, Evaluator.
"""Declarative selector/value evaluation; no archive or script-format I/O."""

import random
import struct
from .binary import FormatError
from typing import Dict, Any
from .scripts import Instance, Connection


def pack(fmt, *values : Any) -> Any:
    """A shortcut to struct's pack function"""
    return struct.pack(">" + fmt, *values)


def selected(operation : Dict[str, Any], area : Any, layer : int, instance : Instance | None = None, connection : Connection | None = None) -> bool:
    """Check whether an operation is applicable to a set of script object parameters"""
    criteria = [("mrea_ids", area), ("layer_indexes", layer)]
    # Add instance info if applicable
    if instance is not None:
        criteria += [
            ("script_types", instance.kind),
            (
                "source_object_ids"
                if "source_object_ids" in operation
                else "object_ids",
                instance.identity,
            ),
        ]

    # Add connection info if applicable
    if connection is not None:
        criteria += [
            ("states", connection.state),
            ("messages", connection.message),
            ("target_ids", connection.target),
        ]

    return all(
        (not operation.get(key) or value in operation[key] for key, value in criteria)
    )


# NOTE : Again, I'm getting mixed signals on what this class does.
# It seems to evaluate an expression, but it seems more like deserialization than anything ?
class Evaluator:
    def __init__(self, seed : Any = None) -> None:
        self.random = random.Random(seed)
        self.cursors : Dict[int, Any] = {}
        self.propertyWrites = 0

    def value(self, expression : Dict[str, Any], original : bytes) -> Any:
        """Evaluates the value of a given expression ?"""
        kind = expression["kind"]

        if kind == "BPropertyValue":
            return expression["value"]

        if kind == "U32AdditionPropertyValue":
            if len(original) < 4:
                raise FormatError("Truncated arithmetic property")

            return pack(
                "I",
                int.from_bytes(original[:4], "big")
                + int.from_bytes(expression["value"], "big")
                # NOTE : What does this mask mean ?
                & 4294967295,
            )

        if kind == "RandomColorPropertyValue":
            return pack("4f", *(self.random.randrange(256) / 255 for _ in range(4)))

        if kind == "RepeatPropertyValue":
            values = expression["property_values"]

            if not values:
                raise FormatError("Empty repeating property rule")

            identity = id(expression)
            cursor = self.cursors.get(identity, 0)
            result = values[cursor]
            self.cursors[identity] = (cursor + 1) % len(values)

            return result

        raise FormatError("Unknown property expression: " + kind)
