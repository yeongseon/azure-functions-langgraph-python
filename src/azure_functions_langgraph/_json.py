from __future__ import annotations

import dataclasses
import json
from typing import Any

from langchain_core.messages import BaseMessage, message_to_dict
from langgraph.types import Interrupt
from pydantic import BaseModel


def dumps(value: Any, *, allow_nan: bool = True) -> str:
    return json.dumps(value, default=_default, allow_nan=allow_nan)


def dumps_native_stream(value: Any, *, structural: bool = False, native_json: bool = False) -> str:
    """Encode interrupts and opted-in structured state, retaining legacy custom fallbacks."""

    def encode(item: Any) -> Any:
        if isinstance(item, (BaseMessage, BaseModel)):
            return _default(item)
        if isinstance(item, Interrupt):
            return {
                field.name: _dataclass_prompt(item.value, preserve_interrupt_fields=True)
                if field.name == "value" and (structural or native_json)
                else getattr(item, field.name)
                for field in dataclasses.fields(item)
            }
        if structural and dataclasses.is_dataclass(item) and not isinstance(item, type):
            return {field.name: getattr(item, field.name) for field in dataclasses.fields(item)}
        return _default(item)

    return json.dumps(value, default=encode, allow_nan=False)


def dumps_native_invoke(
    value: Any,
    *,
    allow_nan: bool = True,
    dataclass_values: bool = False,
    dataclass_prompts: bool = False,
) -> str:
    def encode(item: Any) -> Any:
        if dataclass_prompts and isinstance(item, Interrupt):
            return {
                "value": _dataclass_prompt(item.value),
                "id": item.id,
            }
        if (
            dataclass_values
            and dataclasses.is_dataclass(item)
            and not isinstance(item, (type, Interrupt))
        ):
            return dataclasses.asdict(item)
        return _native_invoke_default(item)

    return json.dumps(value, default=encode, allow_nan=allow_nan)


def _dataclass_prompt(value: Any, *, preserve_interrupt_fields: bool = False) -> Any:
    root = [value]
    copies: dict[int, tuple[Any, Any]] = {}
    pending: list[tuple[Any, Any, Any]] = [(root, 0, value)]
    while pending:
        parent, key, item = pending.pop()
        identity = id(item)
        if identity in copies:
            parent[key] = copies[identity][1]
            continue
        if isinstance(item, (BaseMessage, BaseModel)) and preserve_interrupt_fields:
            parent[key] = item
            continue
        if isinstance(item, Interrupt) and not preserve_interrupt_fields:
            item = {"value": item.value, "id": item.id}
        elif dataclasses.is_dataclass(item) and not isinstance(item, type):
            item = (
                {field.name: getattr(item, field.name) for field in dataclasses.fields(item)}
                if preserve_interrupt_fields
                else dataclasses.asdict(item)
            )
        if isinstance(item, dict):
            copied = dict(item.items()) if preserve_interrupt_fields else dict(item)
            copies[identity] = (item, copied)
            parent[key] = copied
            pending.extend((copied, name, child) for name, child in item.items())
        elif isinstance(item, (list, tuple)):
            sequence = list(item)
            copies[identity] = (item, sequence)
            parent[key] = sequence
            pending.extend((sequence, index, child) for index, child in enumerate(item))
        else:
            parent[key] = item
    return root[0]


def _native_invoke_default(value: Any) -> Any:
    if isinstance(value, Interrupt):
        return {"value": value.value, "id": value.id}
    return _default(value)


def _default(value: Any) -> Any:
    if isinstance(value, BaseMessage):
        return message_to_dict(value)
    if isinstance(value, BaseModel):
        return value.model_dump(mode="json")
    return str(value)


def encode_interrupts(original: Any, serialized: Any) -> Any:
    """Normalize interrupt leaves in an already serialized copy, preserving custom serializers."""
    if isinstance(original, Interrupt):
        return {"value": serialized["value"], "id": original.id}
    if isinstance(serialized, dict):
        if dataclasses.is_dataclass(original) and not isinstance(original, type):
            for field in dataclasses.fields(original):
                if field.name in serialized:
                    serialized[field.name] = encode_interrupts(
                        getattr(original, field.name), serialized[field.name]
                    )
        elif isinstance(original, dict):
            for key in original.keys() & serialized.keys():
                serialized[key] = encode_interrupts(original[key], serialized[key])
    elif isinstance(serialized, (list, tuple)) and isinstance(original, (list, tuple)):
        if len(original) != len(serialized):
            return serialized
        normalized = [
            encode_interrupts(item, encoded)
            for item, encoded in zip(original, serialized, strict=True)
        ]
        if isinstance(serialized, list):
            serialized[:] = normalized
        elif any(item is not encoded for item, encoded in zip(normalized, serialized, strict=True)):
            return tuple(normalized)
    return serialized


__all__ = ["dumps"]
