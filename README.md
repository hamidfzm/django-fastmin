# django-fastmin

Minify Django's HTML responses with [fastmin](https://pypi.org/project/fastmin/), a Rust HTML minifier that keeps the page rendering the same in browsers. It runs in sync (WSGI) and async (ASGI) projects without moving requests between threads.

```bash
pip install django-fastmin
```

Add the middleware last, below `GZipMiddleware`, `ConditionalGetMiddleware` and `FetchFromCacheMiddleware`, so pages are minified before they are compressed, tagged or cached:

```python
MIDDLEWARE = [
    'django.middleware.cache.UpdateCacheMiddleware',
    'django.middleware.gzip.GZipMiddleware',
    'django.middleware.http.ConditionalGetMiddleware',
    # ...
    'django.middleware.cache.FetchFromCacheMiddleware',
    'django_fastmin.HtmlMinMiddleware',
]
```

Placed above `FetchFromCacheMiddleware`, it would minify cached pages again on every hit, exempt ones included.

## Settings

| Setting | Default | |
|---|---|---|
| `MINIFY_HTML` | `not DEBUG` | Set `True` to minify in development too, `False` to turn it off. |
| `MINIFY_HTML_OPTIONS` | `{}` | Keyword options for `fastmin.minify_html`, such as `{'keep_comments': True}`. `minify_css` is on unless set to `False`. An unknown option stops the server at startup. |

Django's test runner sets `DEBUG = False`, so pages are minified in tests too. Minified HTML drops optional end tags (`<p>a</p>` becomes `<p>a`), so set `MINIFY_HTML = False` in test settings if tests compare HTML.

## Exempt a view

```python
from django.utils.decorators import method_decorator
from django_fastmin import htmlmin_exempt

@htmlmin_exempt
def raw(request): ...

@method_decorator(htmlmin_exempt, name='dispatch')
class RawView(View): ...
```

The decorator marks the view instead of wrapping it, so async views stay async. Like `csrf_exempt`, it only works on the view Django resolves: decorating a `View` class, or its `get` instead of `dispatch`, has no effect, and neither does a `functools.partial` or a wrapper without `functools.wraps` around the view.

## What is minified

Responses with `Content-Type: text/html` in UTF-8. One sent without a charset gets `charset=utf-8` added to its `Content-Type`, unless its body is not UTF-8, contains an escape character (as ISO-2022-JP does), or has a `<meta>` tag that names another charset, in which case it is left alone. These are left alone too: streaming responses (including `FileResponse`), responses that already have a `Content-Encoding`, status 204, 206 and 304, and exempt views. `Content-Length` is corrected when it is set. If fastmin raises, the page is served unminified and a warning is logged to `django_fastmin`.

Under ASGI, pages of 64 KiB or more are minified in a worker thread so they do not hold up the event loop.

`minify_css` rewrites inline `<style>` and `style` attributes, which breaks a Content-Security-Policy that allows styles by hash. Comments are removed unless `keep_comments` is set, including server-side include comments.

For Flask see [Flask-HTMLmin](https://github.com/hamidfzm/Flask-HTMLmin), and for FastAPI and Starlette [starlette-fastmin](https://github.com/hamidfzm/starlette-fastmin).

See [CONTRIBUTING.md](CONTRIBUTING.md) to set up, test and send a change.

## License

MIT
