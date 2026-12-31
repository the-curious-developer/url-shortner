
class URLShortenerError(Exception):
    pass


class InvalidURLError(URLShortenerError):
    pass


class URLNotFoundError(URLShortenerError):
    pass


class InvalidExpiryError(URLShortenerError):
    pass


class DuplicateShortCodeError(URLShortenerError):
    pass


class InvalidAliasError(URLShortenerError):
    pass

