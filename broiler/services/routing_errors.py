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


class RoutingPointError(RoutingError):
    """A position, not the service, is the problem.

    A coordinate that is out of range, looks swapped, lies outside the area the
    routing map covers, is too far from any road, or has no road route to the
    other end. The cause is the data, so a straight-line "estimate" would only
    hide it: callers show this sentence instead and never fall back to a ruler.
    """

    status = 422


class RoutingNoSegmentError(RoutingPointError):
    """The router could not put one position on any road it knows.

    ``index`` is the position's place in the list sent to the router (sources
    first, then destinations), when the router said which one; otherwise None.
    """

    def __init__(self, message, index=None):
        super().__init__(message)
        self.index = index


class RoutingRequestTooLargeError(RoutingPointError, RoutingLimitError):
    """One request needs more road lookups than a login may ever use for it.

    Asking again later cannot help: the request itself must be made smaller, so
    this is shown to the person and never answered with a straight-line estimate.
    It is also a limit error, so code that handles "a limit was reached" still sees it;
    its status is the point error's 422.
    """
