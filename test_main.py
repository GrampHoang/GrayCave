import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import main


class CheckpointTests(unittest.TestCase):
    def test_equal_timestamps_across_pages_are_included(self):
        def page(rows, next_url):
            return io.BytesIO(json.dumps({"articles": rows, "next_page": next_url}).encode())

        since = datetime.fromisoformat("2026-01-01T00:00:00Z")
        rows = [{"id": i, "updated_at": stamp} for i, stamp in enumerate([
            "2026-01-01T00:01:00Z", "2026-01-01T00:00:00Z", "2026-01-01T00:00:00Z", "2025-12-31T23:59:59Z",
        ])]
        with patch.object(main, "urlopen", side_effect=[page(rows[:2], "page2"), page(rows[2:], "unused")]):
            self.assertEqual(list(main.iter_zendesk_articles(since)), rows[:3])

    def test_baseline_reuses_existing_parts_and_checkpoints_only_on_success(self):
        old = {"id": 1, "title": "Pair", "html_url": "https://example.com/pair", "body": "<p>Enter code</p>", "draft": False}
        missing = dict(old, id=2, title="Unpair")
        digest = sha256(b"# Pair\n\nArticle URL: https://example.com/pair\n\nEnter code\n").hexdigest()
        existing = SimpleNamespace(id="file-existing", status="completed", attributes={"article_id": "1", "sha256": digest, "part": 1})
        store = SimpleNamespace(id="vs_test", metadata={"owner": "test"})
        with tempfile.TemporaryDirectory() as temp, patch.object(main, "ROOT", Path(temp)), patch.dict(os.environ, {"OPENAI_VECTOR_STORE_ID": store.id, "OPENAI_API_KEY": "offline"}), patch.object(main, "OpenAI") as sdk, patch.object(main, "iter_zendesk_articles", return_value=[old, missing]) as feed, redirect_stdout(io.StringIO()):
            client = sdk.return_value.__enter__.return_value
            stores = client.vector_stores
            stores.retrieve.return_value = store
            stores.files.list.return_value = [existing]
            stores.files.upload_and_poll.side_effect = [TimeoutError(), SimpleNamespace(id="file-new", status="completed")]
            with self.assertRaises(TimeoutError):
                main.main()
            stores.update.assert_not_called()
            main.main()
            for call in stores.files.upload_and_poll.call_args_list:
                self.assertEqual(call.kwargs["attributes"]["article_id"], "2")
            stores.files.delete.assert_not_called()
            self.assertEqual(feed.call_args.args, (None,))
            metadata = stores.update.call_args.kwargs["metadata"]
            self.assertEqual(metadata["owner"], "test")
            store.metadata = metadata
            feed.return_value = []
            stores.files.reset_mock()
            main.main()
            feed.assert_called_with(datetime.fromisoformat(metadata[main.CHECKPOINT_KEY]))
            stores.files.list.assert_not_called()
            stores.files.upload_and_poll.assert_not_called()


if __name__ == "__main__":
    unittest.main()
