from __future__ import annotations

from .config import Settings
from .firestore_store import FirestoreStore
from .store import Store


def make_store(settings: Settings) -> Store | FirestoreStore:
    if settings.firestore_project:
        return FirestoreStore(settings.firestore_project)
    return Store(settings.resolved_database_url)
