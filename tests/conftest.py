import django
from django.conf import settings


def pytest_configure() -> None:
    settings.configure(
        DEBUG=False,
        ROOT_URLCONF='tests.urls',
        ALLOWED_HOSTS=['*'],
        SECRET_KEY='test',
        MIDDLEWARE=[
            'django.middleware.gzip.GZipMiddleware',
            'django.middleware.http.ConditionalGetMiddleware',
            'django.middleware.common.CommonMiddleware',
            'django_fastmin.HtmlMinMiddleware',
        ],
        TEMPLATES=[{
            'BACKEND': 'django.template.backends.django.DjangoTemplates',
        }],
    )
    django.setup()
