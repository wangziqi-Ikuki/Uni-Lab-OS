"""资源与 Site 共用的完整 2D/3D 几何描述。"""

from __future__ import annotations

from typing import Any, Dict, Literal, Optional

from pydantic import BaseModel, Field
from typing_extensions import TypedDict


class ResourceDictPositionSizeType(TypedDict):
    depth: float
    width: float
    height: float


class ResourceDictPositionSize(BaseModel):
    depth: float = Field(description="Depth", default=0.0)  # z
    width: float = Field(description="Width", default=0.0)  # x
    height: float = Field(description="Height", default=0.0)  # y


class ResourceDictPositionScaleType(TypedDict):
    x: float
    y: float
    z: float


class ResourceDictPositionScale(BaseModel):
    x: float = Field(description="x scale", default=0.0)
    y: float = Field(description="y scale", default=0.0)
    z: float = Field(description="z scale", default=0.0)


class ResourceDictPositionObjectType(TypedDict):
    x: float
    y: float
    z: float


class ResourceDictPositionObject(BaseModel):
    x: float = Field(description="X coordinate", default=0.0)
    y: float = Field(description="Y coordinate", default=0.0)
    z: float = Field(description="Z coordinate", default=0.0)


class ResourceDictPositionType(TypedDict):
    size: ResourceDictPositionSizeType
    scale: ResourceDictPositionScaleType
    layout: Literal["2d", "x-y", "z-y", "x-z"]
    position: ResourceDictPositionObjectType
    position3d: ResourceDictPositionObjectType
    rotation: ResourceDictPositionObjectType
    cross_section_type: Literal["rectangle", "circle", "rounded_rectangle"]
    extra: Optional[Dict[str, Any]]


class ResourceDictPosition(BaseModel):
    size: ResourceDictPositionSize = Field(
        description="Resource size", default_factory=ResourceDictPositionSize
    )
    scale: ResourceDictPositionScale = Field(
        description="Resource scale", default_factory=ResourceDictPositionScale
    )
    layout: Literal["2d", "x-y", "z-y", "x-z"] = Field(
        description="Resource layout", default="x-y"
    )
    position: ResourceDictPositionObject = Field(
        description="Resource position", default_factory=ResourceDictPositionObject
    )
    position3d: ResourceDictPositionObject = Field(
        description="Resource position in 3D space", default_factory=ResourceDictPositionObject
    )
    rotation: ResourceDictPositionObject = Field(
        description="Resource rotation", default_factory=ResourceDictPositionObject
    )
    cross_section_type: Literal["rectangle", "circle", "rounded_rectangle"] = Field(
        description="Cross section type", default="rectangle"
    )
    extra: Optional[Dict[str, Any]] = Field(description="Extra data", default=None)


__all__ = [
    "ResourceDictPosition",
    "ResourceDictPositionObject",
    "ResourceDictPositionObjectType",
    "ResourceDictPositionScale",
    "ResourceDictPositionScaleType",
    "ResourceDictPositionSize",
    "ResourceDictPositionSizeType",
    "ResourceDictPositionType",
]
