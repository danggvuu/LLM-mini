"""In-process notebook locks for the single-process local database server."""

import threading
import weakref

_locks = weakref.WeakValueDictionary()
_guard = threading.Lock()


def notebook_lock(database_path, notebook_id):
    key = (str(database_path), notebook_id)
    with _guard:
        lock = _locks.get(key)
        if lock is None:
            lock = threading.RLock()
            _locks[key] = lock
        return lock
