# SPDX-FileCopyrightText: 2026 Davide Crisante and d0 contributors
# SPDX-License-Identifier: Apache-2.0
"""Pydantic transport models, deliberately separate from persistence models."""

from datetime import datetime
from typing import Any, Self

from pydantic import BaseModel, ConfigDict, Field, RootModel, model_validator


class Problem(BaseModel):
    type: str
    title: str
    status: int
    detail: str
    instance: str
    code: str
    correlation_id: str
    errors: list[dict[str, Any]] | None = None


class Health(BaseModel):
    status: str


class NotePath(BaseModel):
    note_id: str = Field(min_length=1, max_length=36)


class NoteCreate(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    content: str = Field(default="", max_length=10_000)


class NotePatch(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    content: str | None = Field(default=None, max_length=10_000)

    @model_validator(mode="after")
    def at_least_one_field(self) -> Self:
        if self.title is None and self.content is None:
            raise ValueError("at least one mutable field is required")
        return self


class NotePublic(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    title: str
    content: str
    created_at: datetime
    updated_at: datetime


class NoteList(RootModel[list[NotePublic]]):
    """OpenAPI-compatible array response for flask-openapi3."""
