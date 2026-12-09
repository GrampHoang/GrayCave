import json
import os
import sys
from collections import defaultdict
from hashlib import sha256
from pathlib import Path
from urllib.error import URLError
from urllib.request import urlopen

from bs4 import BeautifulSoup
from dotenv import load_dotenv, set_key
from markdownify import MarkdownConverter
from openai import APIConnectionError, APIStatusError, OpenAI

ROOT = Path(__file__).resolve().parent
FEED = "https://support.optisigns.com/api/v2/help_center/en-us/articles.json?per_page=100"
CONVERTER = MarkdownConverter(heading_style="ATX", bullets="-", keep_inline_images_in=["td", "th"])
CHUNK_BYTES = 4000


def iter_zendesk_articles():
    url = FEED
    while url:
        with urlopen(url, timeout=60) as response:
            page = json.load(response)
        yield from page["articles"]
        url = page["next_page"]


def render_article_body(article):
    soup = BeautifulSoup(article["body"], "html.parser")
    for element in soup.select("nav, [role=navigation], script, style, .advertisement"):
        element.decompose()
    return CONVERTER.convert_soup(soup).strip().encode("utf-8")


def article_chunks(header, body):
    # UTF-8 byte count upper-bounds byte-pair tokens, including the repeated citation.
    room = CHUNK_BYTES - len(header) - 1
    if room < 4:
        raise ValueError("Article title and URL leave no room for chunk text")
    start = 0
    while start < len(body):
        end = min(start + room, len(body))
        if end < len(body):
            for separator in (b"\n\n", b"\n", b" "):
                split = body.rfind(separator, start, end)
                if split != -1:
                    end = split + len(separator)
                    break
            else:
                while body[end] & 0xC0 == 0x80:
                    end -= 1
        yield header + body[start:end] + b"\n"
        start = end


def sync_articles(client, store_id, output, articles):
    files = client.vector_stores.files
    remote = defaultdict(list)
    for file in files.list(vector_store_id=store_id):
        attrs = file.attributes or {}
        if "article_id" in attrs and "sha256" in attrs:
            remote[attrs["article_id"]].append(file)

    counts = dict(added=0, updated=0, skipped=0, files_indexed=0, chunks_indexed=0)
    output.mkdir(exist_ok=True)
    seen = set()
    for article in articles:
        if article["draft"] or not article["body"]:
            continue
        aid = str(article["id"])
        if aid in seen:
            continue
        seen.add(aid)
        body = render_article_body(article)
        if not body:
            continue
        header = f"# {article['title']}\n\nArticle URL: {article['html_url']}\n\n".encode("utf-8")
        markdown = header + body + b"\n"
        digest = sha256(markdown).hexdigest()
        path = output / f"{aid}.md"
        if not path.exists() or path.read_bytes() != markdown:
            path.write_bytes(markdown)

        old = remote[aid]
        current = {}
        for file in old:
            if file.attributes["sha256"] != digest:
                continue
            if file.status == "in_progress":
                file = files.poll(file.id, vector_store_id=store_id, max_wait_seconds=300)
            if file.status == "completed":
                current[file.attributes.get("part", 0)] = file.id

        # The original pilot uploaded the complete article without a part number.
        keep = set()
        uploads = 0
        if 0 in current:
            keep.add(current[0])
        else:
            for part, chunk in enumerate(article_chunks(header, body), 1):
                if part in current:
                    keep.add(current[part])
                    continue
                indexed = files.upload_and_poll(
                    vector_store_id=store_id,
                    file=(f"{aid}-{part}.md", chunk, "text/markdown"),
                    attributes={"article_id": aid, "sha256": digest, "part": part},
                    chunking_strategy={"type": "static", "static": {"max_chunk_size_tokens": 4096, "chunk_overlap_tokens": 0}},
                    max_wait_seconds=300,
                )
                if indexed.status != "completed":
                    raise RuntimeError(f"Indexing {aid} part {part}: {indexed.status} ({indexed.last_error})")
                uploads += 1
                print(f"indexed article={aid} part={part} file={indexed.id}", flush=True)

        # Only detach old files after the entire new revision is searchable.
        for file in old:
            if file.id not in keep:
                files.delete(file.id, vector_store_id=store_id)
        if any(f.attributes["sha256"] != digest for f in old):
            counts["updated"] += 1
        elif uploads:
            counts["added"] += 1
        else:
            counts["skipped"] += 1
        counts["files_indexed"] += int(uploads > 0)
        counts["chunks_indexed"] += uploads
    return counts


def main():
    env_file = ROOT / ".env"
    load_dotenv(env_file)
    if not os.getenv("OPENAI_API_KEY"):
        sys.exit("Set OPENAI_API_KEY in .env or the environment.")
    with OpenAI() as client:
        store_id = os.getenv("OPENAI_VECTOR_STORE_ID")
        if not store_id:
            store_id = client.vector_stores.create(name="OptiBot support articles").id
            set_key(env_file, "OPENAI_VECTOR_STORE_ID", store_id, quote_mode="never")
            print(f"Created store: {store_id}", flush=True)
        counts = sync_articles(client, store_id, ROOT / "articles", iter_zendesk_articles())
        print(json.dumps({"store": store_id, **counts}), flush=True)


if __name__ == "__main__":
    try:
        main()
    except APIStatusError as error:
        sys.exit(f"OpenAI returned HTTP {error.status_code} (request {error.request_id}).")
    except APIConnectionError:
        sys.exit("Could not reach OpenAI. Check the network connection.")
    except (URLError, TimeoutError, RuntimeError) as error:
        sys.exit(str(error))
