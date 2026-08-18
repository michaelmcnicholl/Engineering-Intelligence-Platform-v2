from engineering_intelligence.persistence.sqlite.audit import AuditRepositoryMixin
from engineering_intelligence.persistence.sqlite.base import SQLiteDatabase
from engineering_intelligence.persistence.sqlite.documents import DocumentRepositoryMixin
from engineering_intelligence.persistence.sqlite.memories import MemoryRepositoryMixin
from engineering_intelligence.persistence.sqlite.operations import OperationalRepositoryMixin


class SQLiteStore(
    SQLiteDatabase,
    DocumentRepositoryMixin,
    OperationalRepositoryMixin,
    MemoryRepositoryMixin,
    AuditRepositoryMixin,
):
    """SQLite implementation of the platform persistence interfaces.

    Callers should type against the narrow protocols in ``persistence.interfaces``.
    This class composes the concrete adapters for local and reference deployments.
    """

    pass
