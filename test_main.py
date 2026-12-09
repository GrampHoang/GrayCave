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
    # Split tied timestamps across two feed pages.
    def test_equal_timestamps_across_pages_are_included(self):
        # Encode one Zendesk response in memory.
        def page(rows, next_url):
            return io.BytesIO(json.dumps({"articles": rows, "next_page": next_url}).encode())

        since = datetime.fromisoformat("2026-01-01T00:00:00Z")
        rows = [{"id": i, "updated_at": stamp} for i, stamp in enumerate([
            "2026-01-01T00:01:00Z", "2026-01-01T00:00:00Z", "2026-01-01T00:00:00Z", "2025-12-31T23:59:59Z",
        ])]
        first_page = {"articles": rows[:2], "next_page": "page2"}
        with patch.object(main, "urlopen", return_value=page(rows[2:], "unused")) as fetch:
            self.assertEqual(list(main.iter_zendesk_articles(first_page, since)), rows[:3])
            fetch.assert_called_once()

    # Interrupt an upload, retry, then sync an empty feed.
    def test_baseline_reuses_existing_parts_and_checkpoints_only_on_success(self):
        old = {"id": 1, "title": "Pair", "html_url": "https://example.com/pair", "body": "<p>Enter code</p>", "draft": False, "updated_at": "2020-01-01T00:00:00Z"}
        missing = dict(old, id=2, title="Unpair")
        digest = sha256(b"# Pair\n\nArticle URL: https://example.com/pair\n\nEnter code\n").hexdigest()
        existing = SimpleNamespace(id="file-existing", status="completed", attributes={"article_id": "1", "sha256": digest, "part": 1})
        store = SimpleNamespace(id="vs_test", metadata={"owner": "test"})
        first_page = {"articles": [old, missing], "count": 2, "next_page": None}
        with tempfile.TemporaryDirectory() as temp, patch.object(main, "ROOT", Path(temp)), patch.dict(os.environ, {"OPENAI_VECTOR_STORE_ID": store.id, "OPENAI_API_KEY": "offline"}), patch.object(main, "OpenAI") as sdk, patch.object(main, "read_zendesk_page", return_value=first_page) as feed, redirect_stdout(io.StringIO()) as log:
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
            metadata = stores.update.call_args.kwargs["metadata"]
            self.assertEqual(metadata["owner"], "test")
            store.metadata = metadata
            feed.return_value = {"articles": [old], "count": 399, "next_page": "not-needed"}
            feed.reset_mock()
            stores.files.reset_mock()
            main.main()
            feed.assert_called_once()
            counts = json.loads(log.getvalue().splitlines()[-1])
            self.assertEqual((counts["skipped"], counts["files_indexed"], counts["chunks_indexed"]), (399, 0, 0))
            stores.files.list.assert_not_called()
            stores.files.upload_and_poll.assert_not_called()


if __name__ == "__main__":
    unittest.main()
