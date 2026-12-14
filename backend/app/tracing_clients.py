"""Shared HTTPX, SQLAlchemy and Redis tracing using the installed clients."""
from functools import wraps
import threading

import httpx
from opentelemetry import propagate
from opentelemetry.trace import SpanKind, Status, StatusCode

from app.request_tracing import body_omission, capture, operation

_installed = False
_lock = threading.Lock()


def _http_attributes(request):
    return {'http.request.method': request.method, 'server.address': request.url.host,
            'server.port': request.url.port or (443 if request.url.scheme == 'https' else 80),
            'url.path': request.url.path, 'url.full': str(request.url)}


def _http_capture(span, request, response, streaming):
    try:
        values = {'request_headers': list(request.headers.multi_items())}
        omitted = body_omission(request.headers.get('content-type', ''))
        if omitted:
            values['request_omitted'] = omitted
        else:
            try:
                values['request_body'] = [request.content]
            except httpx.RequestNotRead:
                values['request_omitted'] = 'stream'
        if response is not None:
            span.set_attribute('http.response.status_code', response.status_code)
            if response.status_code >= 400:
                span.set_status(Status(StatusCode.ERROR))
            values['response_headers'] = list(response.headers.multi_items())
            omitted = 'stream' if streaming else body_omission(response.headers.get('content-type', ''))
            if omitted:
                values['response_omitted'] = omitted
            else:
                try:
                    values['response_body'] = [response.content]
                except httpx.ResponseNotRead:
                    values['response_omitted'] = 'stream'
        else:
            values['response_omitted'] = 'unavailable'
        capture(span, **values)
    except Exception:
        span.set_attribute('app.capture.omitted', 'unavailable')


def _http_send(original):
    @wraps(original)
    def send(self, request, *args, **kwargs):
        with operation(f'HTTP {request.method} {request.url.host}{request.url.path}',
                       kind=SpanKind.CLIENT, attributes=_http_attributes(request)) as span:
            if not span.is_recording():
                return original(self, request, *args, **kwargs)
            propagate.inject(request.headers)
            response = None
            try:
                response = original(self, request, *args, **kwargs)
                return response
            finally:
                _http_capture(span, request, response, kwargs.get('stream', False))
    return send


def _async_http_send(original):
    @wraps(original)
    async def send(self, request, *args, **kwargs):
        with operation(f'HTTP {request.method} {request.url.host}{request.url.path}',
                       kind=SpanKind.CLIENT, attributes=_http_attributes(request)) as span:
            if not span.is_recording():
                return await original(self, request, *args, **kwargs)
            propagate.inject(request.headers)
            response = None
            try:
                response = await original(self, request, *args, **kwargs)
                return response
            finally:
                _http_capture(span, request, response, kwargs.get('stream', False))
    return send


def _before_query(conn, cursor, statement, parameters, execution_context, executemany):
    op = statement.lstrip().split(None, 1)[0].upper() if statement.strip() else 'QUERY'
    manager = operation(f'DB {op}', kind=SpanKind.CLIENT,
                        attributes={'db.system.name': conn.dialect.name, 'db.operation.name': op,
                                    'db.query.text': statement})
    execution_context._trace_operation = manager
    manager.__enter__()


def _after_query(conn, cursor, statement, parameters, execution_context, executemany):
    manager = getattr(execution_context, '_trace_operation', None)
    if manager is not None:
        execution_context._trace_operation = None
        manager.__exit__(None, None, None)


def _query_error(error):
    execution = error.execution_context
    manager = getattr(execution, '_trace_operation', None)
    if manager is not None:
        execution._trace_operation = None
        exc = error.original_exception
        manager.__exit__(type(exc), exc, exc.__traceback__)


def _redis_command(original):
    @wraps(original)
    def execute(self, *args, **kwargs):
        command = str(args[0]).upper() if args else 'COMMAND'
        with operation(f'Redis {command}', kind=SpanKind.CLIENT,
                       attributes={'db.system.name': 'redis', 'db.operation.name': command}):
            return original(self, *args, **kwargs)
    return execute


def instrument_clients():
    global _installed
    with _lock:
        if _installed:
            return
        from redis import Redis
        from sqlalchemy import event
        from sqlalchemy.engine import Engine
        httpx.Client.send = _http_send(httpx.Client.send)
        httpx.AsyncClient.send = _async_http_send(httpx.AsyncClient.send)
        Redis.execute_command = _redis_command(Redis.execute_command)
        event.listen(Engine, 'before_cursor_execute', _before_query)
        event.listen(Engine, 'after_cursor_execute', _after_query)
        event.listen(Engine, 'handle_error', _query_error)
        _installed = True
