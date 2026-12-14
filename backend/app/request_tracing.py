"""Trace requests and business phases; serialize complete bodies and export off-thread."""
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from contextvars import ContextVar, copy_context
from functools import wraps
import inspect
import json
import os
import threading

from opentelemetry import context, propagate, trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import ReadableSpan, SpanLimits, TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor, SpanExporter
from opentelemetry.trace import SpanKind, Status, StatusCode

_provider = None
_provider_pid = None
_span_processor = None
_active_provider = ContextVar('trace_provider', default=None)
_captures = OrderedDict()
_capture_lock = threading.Lock()
# ponytail: match the SDK's 512-span queue; overload drops telemetry, never business work.
_CAPTURE_QUEUE_SIZE = 512
_BUSINESS_KEYS = {
    'contract_id': 'app.contract.id', 'review_id': 'app.review.id',
    'pk_boins': 'app.yonyou.form_instance_id', 'pk_bo': 'app.yonyou.form_id',
    'biz_key': 'app.contract.biz_key', 'filename': 'app.document.filename',
    'rule_id': 'app.rule.id',
}


def capture_enabled():
    return os.getenv('OTEL_TRACE_BODY_ENABLED', 'true').lower() != 'false'


def capture(span, **values):
    """Retain bytes/references only; parsing and serialization belong to the batch worker."""
    if not span.is_recording() or not capture_enabled():
        return
    sc = span.get_span_context()
    with _capture_lock:
        _captures.setdefault((sc.trace_id, sc.span_id), {}).update(values)
        while len(_captures) > _CAPTURE_QUEUE_SIZE:
            _captures.popitem(last=False)


def body_omission(content_type):
    mime = content_type.split(';', 1)[0].strip().lower()
    if mime == 'text/event-stream':
        return 'stream'
    if mime and not (mime.startswith('text/') or 'json' in mime or 'xml' in mime
                     or mime == 'application/x-www-form-urlencoded'):
        return 'binary'
    return None


def _business_attributes(value):
    if not isinstance(value, dict):
        return {}
    return {attr: str(value[key]) for key, attr in _BUSINESS_KEYS.items()
            if isinstance(value.get(key), (str, int))}


def _enrich(attributes, values):
    for direction in ('request', 'response'):
        prefix = f'app.{direction}'
        headers = values.get(f'{direction}_headers')
        if headers is not None:
            # Keep duplicate Set-Cookie headers and credential values as authorized.
            attributes[f'{prefix}.headers'] = json.dumps(headers, ensure_ascii=False)
        omitted = values.get(f'{direction}_omitted')
        if omitted:
            attributes[f'{prefix}.body.omitted'] = omitted
            continue
        chunks = values.get(f'{direction}_body')
        if chunks is None:
            continue
        try:
            body = b''.join(chunks).decode('utf-8')
            attributes[f'{prefix}.body'] = body
            try:
                attributes.update(_business_attributes(json.loads(body)))
            except (ValueError, TypeError):
                pass
        except (UnicodeError, TypeError):
            attributes[f'{prefix}.body.omitted'] = 'unavailable'


class RequestExporter(SpanExporter):
    """Normalize SERVER route names; retain child attributes, events, links and errors."""
    def __init__(self, exporter):
        self.exporter = exporter

    def export(self, spans):
        output = []
        for span in spans:
            attributes = dict(span.attributes or {})
            with _capture_lock:
                values = _captures.pop((span.context.trace_id, span.context.span_id), {})
            if not values and capture_enabled() and 'http.request.method' in attributes and attributes.get('app.execution.location') != 'browser':
                attributes['app.capture.omitted'] = 'queue_full'
            try:
                _enrich(attributes, values)
            except Exception:
                attributes['app.capture.omitted'] = 'unavailable'
            name = span.name
            if span.kind == SpanKind.SERVER:
                method = attributes.get('http.request.method', 'HTTP')
                name = f"{method} {attributes.get('http.route') or 'unmatched'}"
            output.append(ReadableSpan(
                name=name, context=span.context, parent=span.parent, resource=span.resource,
                attributes=attributes, kind=span.kind, status=span.status,
                events=span.events, links=span.links, start_time=span.start_time,
                end_time=span.end_time, instrumentation_scope=span.instrumentation_scope,
            ))
        return self.exporter.export(output)

    def shutdown(self):
        self.exporter.shutdown()


def configure_tracing(service):
    global _provider, _provider_pid, _span_processor
    if os.getenv('OTEL_SDK_DISABLED', '').lower() == 'true' or os.getenv('ROLE', '').lower() == 'migrate':
        return None
    endpoint = os.getenv('OTEL_EXPORTER_OTLP_TRACES_ENDPOINT')
    if not endpoint and os.getenv('OTEL_EXPORTER_OTLP_ENDPOINT'):
        endpoint = os.environ['OTEL_EXPORTER_OTLP_ENDPOINT'].rstrip('/') + '/v1/traces'
    if not endpoint:
        return None
    if _provider is None or _provider_pid != os.getpid():
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
        limits = SpanLimits()
        limits.max_attribute_length = limits.max_span_attribute_length = None
        _provider = TracerProvider(resource=Resource.create({
            'service.name': os.getenv('OTEL_SERVICE_NAME', service),
            'deployment.environment.name': os.getenv('DEPLOY_ENV', 'test'),
            'service.version': os.getenv('APP_VERSION', 'unknown'),
        }), span_limits=limits)
        _span_processor = BatchSpanProcessor(
            RequestExporter(OTLPSpanExporter(endpoint=endpoint, timeout=2)),
            max_queue_size=512, max_export_batch_size=64,
            schedule_delay_millis=1000, export_timeout_millis=2500,
        )
        _provider.add_span_processor(_span_processor)
        trace.set_tracer_provider(_provider)
        _provider_pid = os.getpid()
    return _provider


@contextmanager
def operation(name, *, kind=SpanKind.INTERNAL, attributes=None):
    provider = _active_provider.get()
    if provider is None:
        yield trace.INVALID_SPAN
        return
    with provider.get_tracer('contract-review').start_as_current_span(
        name, kind=kind, attributes=attributes,
    ) as span:
        yield span


def traced(fn):
    """Phase span with stable names; generators attach context only while advancing."""
    name = fn.__module__.removeprefix('app.') + '.' + fn.__qualname__
    try:
        signature = inspect.signature(fn, eval_str=True)
    except NameError:  # A method may refer to its enclosing class before it exists.
        signature = inspect.signature(fn)

    def attributes(args, kwargs):
        bound = signature.bind_partial(*args, **kwargs).arguments
        values = _business_attributes(bound)
        rule = bound.get('rule')
        if rule is not None:
            values.update(_business_attributes({'rule_id': getattr(rule, 'id', None)}))
        item = bound.get('item')
        if isinstance(item, tuple) and item and isinstance(item[0], int):
            values['app.document.page.index'] = item[0]
        return values

    if inspect.isgeneratorfunction(fn):
        @wraps(fn)
        def generator(*args, **kwargs):
            parent, provider = context.get_current(), _active_provider.get()
            iterator_context = copy_context()
            iterator = fn(*args, **kwargs)

            def iterate():
                if provider is None:
                    yield from iterator
                    return
                span = provider.get_tracer('contract-review').start_span(
                    name, context=parent, attributes=attributes(args, kwargs))
                def advance():
                    with trace.use_span(span, end_on_exit=False):
                        try:
                            return True, next(iterator)
                        except StopIteration:
                            return False, None

                def close():
                    with trace.use_span(span, end_on_exit=False):
                        iterator.close()
                try:
                    while True:
                        # Keep ContextVar tokens valid even when threads change between yields.
                        more, item = iterator_context.run(advance)
                        if not more:
                            return
                        yield item
                finally:
                    try:
                        iterator_context.run(close)
                    finally:
                        span.end()
            return iterate()
        return generator
    if inspect.iscoroutinefunction(fn):
        @wraps(fn)
        async def asynchronous(*args, **kwargs):
            with operation(name, attributes=attributes(args, kwargs)):
                return await fn(*args, **kwargs)
        asynchronous.__signature__ = signature
        return asynchronous

    @wraps(fn)
    def synchronous(*args, **kwargs):
        if _active_provider.get() is None:
            return fn(*args, **kwargs)
        with operation(name, attributes=attributes(args, kwargs)) as span:
            result = fn(*args, **kwargs)
            if span.is_recording() and isinstance(result, dict):
                span.set_attributes(_business_attributes(result))
            return result
    synchronous.__signature__ = signature
    return synchronous


class TraceThreadPoolExecutor(ThreadPoolExecutor):
    def submit(self, fn, /, *args, **kwargs):
        return super().submit(copy_context().run, fn, *args, **kwargs)


class RequestTracingMiddleware:
    def __init__(self, app, provider):
        self.app, self.provider = app, provider

    async def __call__(self, scope, receive, send):
        if scope['type'] != 'http':
            return await self.app(scope, receive, send)
        method, path = scope['method'], scope['path']
        headers = [(k.decode('latin1'), v.decode('latin1')) for k, v in scope.get('headers', [])]
        carrier = dict(headers)
        span = self.provider.get_tracer('asgi').start_span(
            f'{method} {path}', context=propagate.extract(carrier), kind=SpanKind.SERVER,
            attributes={'http.request.method': method, 'url.path': path,
                        'url.query': scope.get('query_string', b'').decode('latin1'),
                        'url.full': scope.get('scheme', 'http') + '://' + carrier.get('host', '')
                        + path + ('?' + scope['query_string'].decode('latin1')
                                  if scope.get('query_string') else '')},
        )
        token = context.attach(trace.set_span_in_context(span))
        provider_token = _active_provider.set(self.provider)
        values = {'request_headers': headers}
        enabled = capture_enabled()
        request_complete = False
        req_omitted = body_omission(carrier.get('content-type', ''))
        if req_omitted:
            values['request_omitted'] = req_omitted
        else:
            values['request_body'] = []

        async def traced_receive():
            nonlocal request_complete
            message = await receive()
            if enabled and not req_omitted and message['type'] == 'http.request':
                values['request_body'].append(message.get('body', b''))
                request_complete = not message.get('more_body', False)
            return message

        async def traced_send(message):
            if message['type'] == 'http.response.start':
                code = message['status']
                span.set_attribute('http.response.status_code', code)
                if code >= 400:
                    span.set_status(Status(StatusCode.ERROR))
                rh = [(k, v) for k, v in message.get('headers', []) if k.lower() != b'x-trace-id']
                rh.append((b'x-trace-id', f'{span.get_span_context().trace_id:032x}'.encode('ascii')))
                decoded = [(k.decode('latin1'), v.decode('latin1')) for k, v in rh]
                values['response_headers'] = decoded
                omitted = body_omission(dict(decoded).get('content-type', ''))
                if omitted:
                    values['response_omitted'] = omitted
                else:
                    values['response_body'] = []
                message = {**message, 'headers': rh}
            elif enabled and message['type'] == 'http.response.body' and not values.get('response_omitted'):
                response_mime = dict(values.get('response_headers', [])).get('content-type', '')
                if message.get('more_body') and 'json' not in response_mime:
                    values.pop('response_body', None)
                    values['response_omitted'] = 'stream'
                else:
                    values.setdefault('response_body', []).append(message.get('body', b''))
            await send(message)
        try:
            return await self.app(scope, traced_receive, traced_send)
        except BaseException as exc:
            span.set_status(Status(StatusCode.ERROR))
            span.record_exception(exc)
            span.set_attribute('http.response.status_code', 500)
            raise
        finally:
            if enabled and not req_omitted and not request_complete and carrier.get('content-length', '0') != '0':
                values.pop('request_body', None)
                values['request_omitted'] = 'unread'
            route = scope.get('route')
            if route is not None and getattr(route, 'path', None):
                span.set_attribute('http.route', route.path)
            span.set_attributes(_business_attributes(scope.get('path_params', {})))
            capture(span, **values)
            span.end()
            _active_provider.reset(provider_token)
            context.detach(token)


def setup_tracing(app, service='contract-review', provider=None):
    provider = provider or configure_tracing(service)
    if provider is not None:
        from app.tracing_clients import instrument_clients
        instrument_clients()
        app.add_middleware(RequestTracingMiddleware, provider=provider)
