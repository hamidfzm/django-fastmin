# django-fastmin

Minify Django's HTML responses with [fastmin](https://pypi.org/project/fastmin/), a Rust HTML minifier that keeps the page rendering the same in browsers. It runs in sync (WSGI) and async (ASGI) projects without moving requests between threads.

```bash
pip install django-fastmin
```

Add the middleware below `GZipMiddleware`, `ConditionalGetMiddleware` and the cache middleware, so pages are minified before they are compressed, tagged or cached:

```python
MIDDLEWARE = [
    'django.middleware.gzip.GZipMiddleware',
    'django.middleware.http.ConditionalGetMiddleware',
    # ...
    'django_fastmin.HtmlMinMiddleware',
]
```

## Settings

| Setting | Default | |
|---|---|---|
| `MINIFY_HTML` | `not DEBUG` | Set `True` to minify in development too, `False` to turn it off. |
| `MINIFY_HTML_OPTIONS` | `{}` | Keyword options for `fastmin.minify_html`, such as `{'keep_comments': True}`. `minify_css` is on unless set to `False`. An unknown option stops the server at startup. |

## Exempt a view

```python
from django.utils.decorators import method_decorator
from django_fastmin import htmlmin_exempt

@htmlmin_exempt
def raw(request): ...

@method_decorator(htmlmin_exempt, name='dispatch')
class RawView(View): ...
```

The decorator marks the view instead of wrapping it, so async views stay async.

## What is minified

Responses with `Content-Type: text/html` in UTF-8. These are left alone: streaming responses (including `FileResponse`), responses that already have a `Content-Encoding`, status 204, 206 and 304, and exempt views. `Content-Length` is corrected when it is set. If fastmin raises, the page is served unminified and a warning is logged to `django_fastmin`.

Under ASGI, pages of 64 KiB or more are minified in a worker thread so they do not hold up the event loop.

For Flask see [Flask-HTMLmin](https://github.com/hamidfzm/Flask-HTMLmin), and for FastAPI and Starlette [starlette-fastmin](https://github.com/hamidfzm/starlette-fastmin).

## License

MIT
