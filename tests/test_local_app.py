import os
from contextlib import closing
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from scripts.local_app import backup_sqlite_database, get_app_data_dir


class LocalAppTests(unittest.TestCase):
    def test_configured_data_directory_takes_precedence(self):
        with TemporaryDirectory() as tmp_dir:
            with patch.dict(os.environ, {"APP_DATA_DIR": tmp_dir}):
                self.assertEqual(get_app_data_dir(), Path(tmp_dir).resolve())

    def test_database_backup_keeps_only_requested_number(self):
        with TemporaryDirectory() as tmp_dir:
            app_data_dir = Path(tmp_dir)
            database_path = app_data_dir / "database.sqlite3"

            with closing(sqlite3.connect(database_path)) as connection:
                connection.execute("CREATE TABLE state (value INTEGER)")
                connection.execute("INSERT INTO state VALUES (0)")
                connection.commit()

            for index in range(4):
                with closing(sqlite3.connect(database_path)) as connection:
                    connection.execute("UPDATE state SET value = ?", (index,))
                    connection.commit()
                backup_sqlite_database(app_data_dir, keep=2)

            backups = sorted((app_data_dir / "backups").glob("*.sqlite3"))
            self.assertEqual(len(backups), 2)

            with closing(sqlite3.connect(backups[-1])) as connection:
                value = connection.execute("SELECT value FROM state").fetchone()[0]

            self.assertEqual(value, 3)


if __name__ == "__main__":
    unittest.main()
