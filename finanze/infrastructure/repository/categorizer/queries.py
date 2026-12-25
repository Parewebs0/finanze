from enum import Enum

CATEGORIZER_CONNECTION_KEY = "expenseCategorizerConnection"


class CategorizerConnectionQueries(str, Enum):
    GET = 'SELECT value FROM settings WHERE "key" = ?'

    UPSERT = (
        'INSERT OR REPLACE INTO settings ("key", value, updated_at) VALUES (?, ?, ?)'
    )

    DELETE = 'DELETE FROM settings WHERE "key" = ?'
