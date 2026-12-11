# OptiBot Mini-Clone

`main.py` scrapes English articles from the OptiSigns Help Center, converts them to Markdown, and uploads them via API to an OpenAI vector store. In Playground, OptiBot uses **File Search** to retrieve relevant passages; its system instructions tell it to answer only from those passages and cite the source articles.

## Setup and local run

1. Install [uv](https://docs.astral.sh/uv/getting-started/installation/) and open a terminal in the project directory. On first setup, copy `.env.sample` to `.env`; don’t overwrite an existing `.env`.
2. Set `OPENAI_API_KEY` in `.env` to a [project API key](https://platform.openai.com/api-keys) with permission to upload files and manage vector stores. Keep `.env` out of Git.
3. **Existing store:** set `OPENAI_VECTOR_STORE_ID` to its `vs_...` ID from the same project. **New store:** leave it blank. On startup, `main.py` creates **OptiBot support articles**, prints its ID, and saves it to `.env` for the next run.
4. Run `uv run --no-project --python 3.13 --with-requirements requirements.txt python -u main.py`. This installs the dependencies and runs one sync. A successful run ends with JSON counts in the terminal; rerunning skips unchanged articles.

## Indexing and logs

- **Source:** Zendesk article bodies → `articles/<id>.md`, with headings, links, fenced code, and an `Article URL:` for citations.
- **Chunking:** split at paragraph boundaries where possible; repeat the title and URL per part. Each part fits in 4,000 UTF-8 bytes (4,096-token indexing window, no overlap).
- **First run:** scan the full feed. Matching articles already in the store are reused; only missing or changed content is uploaded.
- **Daily runs:** scan newest-first and stop at the first article older than the checkpoint. The store saves the run’s UTC start time only after success, so a failed run can be retried.
- **Counts:** `added` and `updated` count new and replaced articles. `skipped` includes matching hashes and articles older than the checkpoint, using Zendesk’s feed total without re-fetching them. An unchanged 399-article feed reports 399 skipped and zero uploads.

## Daily job (GitHub Actions)

- In **Settings → Secrets and variables → Actions**, add secret `OPENAI_API_KEY` and variable `OPENAI_VECTOR_STORE_ID` (the existing Playground store). GitHub runners do not use your local `.env`.
- Add the Gist owner’s `GIST_TOKEN` as an Actions secret (Gist write permission only). The workflow uses it to update the same unlisted Gist after each run.
- **Timer:** in [cron-job.org](https://console.cron-job.org/jobs), create one enabled job for **03:17 UTC daily** (`17 3 * * *`, timezone `UTC`). Set **POST** to `https://api.github.com/repos/GrampHoang/GrayCave/actions/workflows/daily-sync.yml/dispatches` with body `{"ref":"main"}`.
- **Headers:** `Content-Type: application/json` and `Authorization: Bearer <token>`. Use a [fine-grained GitHub token](https://github.com/settings/personal-access-tokens/new) limited to **GrayCave → Actions: Read and write**. Renew it before expiry; cron-job.org does not need the OpenAI or Gist key.
- **Verify:** a successful timer request means GitHub accepted the dispatch. Check the resulting `workflow_dispatch` run and match its run ID to the public log below.
- [Daily runs and logs](https://github.com/GrampHoang/GrayCave/actions/workflows/daily-sync.yml)
- [Public daily run log and counts](https://gist.github.com/GrampHoang/b5798dd19433f19359826846f6968ba4). Gist is a temporary solution for this test (easy to setup and also belong to Github), it's not a great for actual logging purpose with easily readable timeline/history.

## Playground verification

- Open [Playground](https://platform.openai.com/playground) in the **same OpenAI project**. Enable **File Search**, select the store matching `OPENAI_VECTOR_STORE_ID`, and paste this into **system instructions** (not the chat):

```text
You are OptiBot, the customer-support bot for OptiSigns.com.

• Tone: helpful, factual, concise.

• Only answer using the uploaded docs.

• Max 5 bullet points; else link to the doc.

• Cite up to 3 "Article URL:" lines per reply.
```
## Example: "How do I add a YouTube video"
![How do I add a YouTube video?](https://github.com/GrampHoang/GrayCave/blob/main/OpAIAssist_Prove.png)
