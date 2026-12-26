"""Why a review action was refused. The API maps each to one HTTP status."""


class KnowledgeError(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class NotFound(KnowledgeError):
    """404. Also for things that exist but that the user may not see."""

    def __init__(self) -> None:
        super().__init__("not_found")


class Forbidden(KnowledgeError):
    """403: the user can see it but their role does not allow the action."""

    def __init__(self) -> None:
        super().__init__("forbidden")


class Conflict(KnowledgeError):
    """409: someone else changed it, or its state does not allow the action."""


class Invalid(KnowledgeError):
    """422: the request itself is wrong, such as a passage that is not in the document."""
