APP_NAME = "Ритм"
APP_ID = "Ritm"
VERSION = "1.0.0"
try:  # при сборке релиза build.ps1 -Version подставляет версию из git-тега
    from ._version import VERSION  # noqa: F401,F811
except ImportError:
    pass
