"""Synthetic exception types used by the test suite."""


class Boom(Exception):
    pass


class Timeout(Exception):
    pass


class CleanupBoom(Exception):
    pass
