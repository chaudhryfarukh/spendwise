class SpendwiseError(Exception):
    """An error caused by user input or local files, shown without a traceback."""


class MoneyError(SpendwiseError):
    pass


class RatesError(SpendwiseError):
    pass


class ConfigError(SpendwiseError):
    pass


class NotFoundError(SpendwiseError):
    pass


class CsvFormatError(SpendwiseError):
    pass
