from fd_settings import *  # noqa: F401,F403

DEBUG = False
ALLOWED_HOSTS = ["*"]
SECURE_SSL_REDIRECT = False
SESSION_COOKIE_SECURE = False
CSRF_COOKIE_SECURE = False
SECURE_HSTS_SECONDS = 0
MIDDLEWARE = list(MIDDLEWARE) + ["perfmw.Measure"]  # noqa: F405
