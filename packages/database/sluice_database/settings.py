"""platform.platform_settings reader. A value of JSON null means "not configured", and reading it raises."""
from sqlalchemy import Connection, text


class NotConfigured(Exception):
    def __init__(self, key: str):
        super().__init__(f"platform setting {key!r} is not configured; an admin must set it")
        self.key = key


def get_setting(conn: Connection, key: str):
    row = conn.execute(text("SELECT value FROM platform.platform_settings WHERE key = :k"), {"k": key}).first()
    if row is None or row[0] is None:
        raise NotConfigured(key)
    return row[0]
