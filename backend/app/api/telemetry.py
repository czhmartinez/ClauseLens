"""Authenticated browser spans join the same environment's bounded OTLP batch queue."""
import time
from typing import Annotated, Literal

from fastapi import APIRouter, Depends
from opentelemetry.sdk.trace import ReadableSpan
from opentelemetry.trace import SpanContext, SpanKind, Status, StatusCode, TraceFlags
from pydantic import BaseModel, Field, FiniteFloat, StringConstraints, field_validator, model_validator

from app import request_tracing as tracing
from app.request_tracing import traced
from app.deps import CurrentUser, get_current_user

router = APIRouter(prefix='/telemetry', tags=['telemetry'])
Text = Annotated[str, StringConstraints(max_length=4096)]


class BrowserSpan(BaseModel):
    name: Literal['browser.http', 'browser.ocr', 'browser.ocr.models', 'browser.ocr.render',
                  'browser.ocr.page', 'browser.docx']
    trace_id: str = Field(pattern=r'^[0-9a-f]{32}$')
    span_id: str = Field(pattern=r'^[0-9a-f]{16}$')
    parent_span_id: str | None = Field(default=None, pattern=r'^[0-9a-f]{16}$')
    start_ms: float = Field(allow_inf_nan=False)
    end_ms: float = Field(allow_inf_nan=False)
    error: bool = False
    attributes: dict[Annotated[str, StringConstraints(max_length=128)], Text | int | FiniteFloat | bool] = Field(default_factory=dict, max_length=16)

    @field_validator('trace_id', 'span_id', 'parent_span_id')
    @classmethod
    def nonzero_id(cls, value):
        if value is not None and not int(value, 16):
            raise ValueError('invalid span identity')
        return value

    @model_validator(mode='after')
    def bounded_time(self):
        now = time.time() * 1000
        if self.span_id == self.parent_span_id:
            raise ValueError('a span cannot be its own parent')
        if not now - 86400000 <= self.start_ms <= self.end_ms <= now + 600000:
            raise ValueError('invalid browser span time range')
        return self


class BrowserBatch(BaseModel):
    spans: list[BrowserSpan] = Field(max_length=32)


@router.post('/spans', status_code=204)
@traced
def ingest(body: BrowserBatch, user: CurrentUser = Depends(get_current_user)):
    provider, processor = tracing._active_provider.get(), tracing._span_processor
    if provider is None or processor is None:
        return
    for value in body.spans:
        tid = int(value.trace_id, 16)
        parent = (SpanContext(tid, int(value.parent_span_id, 16), True, TraceFlags(1))
                  if value.parent_span_id else None)
        # Browser identity/time is validated above. Keep its actual span ID so that
        # the API's traceparent points to an existing CLIENT span rather than an orphan.
        processor.on_end(ReadableSpan(
            name=value.name,
            context=SpanContext(tid, int(value.span_id, 16), False, TraceFlags(1)),
            parent=parent, resource=provider.resource,
            kind=SpanKind.CLIENT if value.name == 'browser.http' else SpanKind.INTERNAL,
            attributes={**value.attributes, 'app.execution.location': 'browser', 'app.user.name': user.name},
            status=Status(StatusCode.ERROR if value.error else StatusCode.UNSET),
            start_time=int(value.start_ms * 1000000), end_time=int(value.end_ms * 1000000),
        ))
