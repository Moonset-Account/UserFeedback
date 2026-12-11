import sys

try:
    import playwright
    print("playwright:", playwright.__file__)
except Exception as error:  # noqa: BLE001
    print("import-error:", type(error).__name__, error)
    sys.exit(1)

try:
    from playwright.sync_api import sync_playwright
    print("sync_api: ok")
except Exception as error:  # noqa: BLE001
    print("sync-api-error:", type(error).__name__, error)
    sys.exit(2)
