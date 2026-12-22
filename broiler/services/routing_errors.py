"""The errors routing can raise, kept apart so every routing module can share them.

Every one carries a sentence fit to show a person. None carries a request
address: that holds the API key and the coordinates, and errors are logged.
"""


class RoutingError(Exception):
    """The provider could not answer. Carries a sentence fit to show a user."""

    #: HTTP status a view should answer with when it shows this error itself.
    status = 503


class RoutingQuotaError(RoutingError):
    """The day's allowance, or the provider's own, is used up."""


class RoutingLimitError(RoutingQuotaError):
    """A limit this ERP sets was reached: somebody's own, or the day's."""

    status = 429


class RoutingUnavailableError(RoutingError):
    """Routing is down for now: the provider is not answering, or answering too slowly."""


class RoutingBusyError(RoutingUnavailableError):
    """Every routing slot on this server is in use. Asking again in a moment will work."""


class RoutingConfigError(RoutingError):
    """The routing settings are unsafe or incomplete, so no call is made."""
