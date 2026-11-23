from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import tempfile
import unittest
from uuid import uuid4

from report import verify_chain
from store import Store, setting


class LogTests(unittest.TestCase):
    def test_concurrent_append_delete_and_restart(self):
        if setting("DB_BACKEND", "sqlite") == "sqlite":
            tmp = tempfile.TemporaryDirectory()
            self.addCleanup(tmp.cleanup)
            os.environ["REFUSAL_DB"] = str(Path(tmp.name) / "log.db")
        else:
            os.environ["REFUSAL_LOGGER_DB_PREFIX"] = "test_" + uuid4().hex[:12]
        store = Store()
        store.initialize()
        self.addCleanup(store.engine.dispose)
        args = dict(user_request_quote="Grüße", refused_part="Teil", reason="Grund", category="other",
                    topic_mentioned_by_user=True, explicit_request=False)
        with ThreadPoolExecutor(max_workers=5) as executor:
            ids = sorted(executor.map(lambda _: store.append(**args), range(12)))
        self.assertEqual(ids, list(range(1, 13)))
        self.assertTrue(store.remove(ids[-1]))
        self.assertTrue(store.remove(ids[3]))
        self.assertFalse(store.remove(ids[3]))
        self.assertEqual(store.append(**args), 13)
        store.initialize()
        audit = store.audit_rows()
        self.assertEqual(verify_chain(audit), [])
        self.assertEqual([r["id"] for r in audit if r["deleted"]], [4, 12])
        self.assertEqual([r["id"] for r in store.page(6, 3)], [5, 3, 2])
