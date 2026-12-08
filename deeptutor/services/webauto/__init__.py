"""Web-automation persistence services."""

from deeptutor.services.webauto.store import (
    WebAutoStore,
    get_webauto_store,
    reset_webauto_store,
)

__all__ = ["WebAutoStore", "get_webauto_store", "reset_webauto_store"]
