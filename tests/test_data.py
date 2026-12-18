import shutil
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from echo import DataStore

DATA = Path(__file__).resolve().parents[1] / "data"


class SnapshotTest(unittest.TestCase):
    def test_release(self):
        store = DataStore(DATA)
        self.assertEqual(len(store.tables), 14)
        for name in store.tables:
            with self.subTest(table=name):
                self.assertGreater(store.load(name).num_rows, 0)

    def test_modified_input(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "metadata").mkdir()
            (root / "clean").mkdir()
            shutil.copy(DATA / "metadata/echo_v1_rc1.csv", root / "metadata")
            (root / "clean/policy.parquet").write_bytes(b"changed")
            with self.assertRaisesRegex(ValueError, "checksum"):
                DataStore(root).load("policy")
