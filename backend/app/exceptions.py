class URLShortenerError(Exception):
    """Base class for errors raised by the application."""


class URLNotFoundError(URLShortenerError):
    pass


class InvalidAliasError(URLShortenerError):
    pass


class InvalidExpiryError(URLShortenerError):
    pass


class AliasTakenError(URLShortenerError):
    pass


class InvalidURLError(URLShortenerError):
    pass
