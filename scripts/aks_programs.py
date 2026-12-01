"""Programs the laptop pipes into a tenant's pod on AKS (D47): what has to happen next to the data.

uv run python scripts/aks_programs.py seed TRIAGE_REPO
    a program that indexes ticket-triage-agent's knowledge base (kb/articles/*.md, kb/tickets.jsonl) into the
    `knowledge` container, as its scripts/seed_kb.py does
uv run python scripts/aks_programs.py upload MEETINGS_REPO RECORDING MEETING_ID EXPECT
    a program that uploads a recording and then its meeting.json, as meeting-summarizer's scripts/upload_meeting.py
    does (title and attendees from its eval/meetings/<EXPECT>.json)

Each prints one self-contained Python program (its data inlined, base64 for the recording) for
`kubectl exec -i <pod> -c functions -- python3 -`. Why in the pod: Cosmos DB and the meetings account have no public
endpoint for the laptop (D40), and the pod already has the tenant's workload identity, its data roles and the
network path; the image has the app's own code (/home/site/wwwroot) but not the tenant repo's scripts or data.
The programs use the app's own modules, so the chunking, the embeddings and the manifest are the app's.
"""

import base64
import hashlib
import json
import sys
from pathlib import Path

PREAMBLE = """import base64, json, sys
sys.path[:0] = ["/home/site/wwwroot/.python_packages/lib/site-packages", "/home/site/wwwroot"]
DATA = json.loads(base64.b64decode({data!r}).decode())
"""

SEED = """from triage import cosmos, retrieval
from triage.ai import OpenAIEmbedder

docs = []
for name, text in DATA["articles"]:
    docs += retrieval.chunk_markdown(name, text)
for ticket in DATA["tickets"]:
    docs.append(retrieval.ticket_document(ticket))
embedder = OpenAIEmbedder()
count = retrieval.Retriever(cosmos.kb_container(), embedder).index(docs)
kb = sum(d.kind == "kb" for d in docs)
print(f"Indexed {count} documents ({kb} KB chunks, {count - kb} tickets) with {embedder.model}")
"""

UPLOAD = """from azure.storage.blob import ContentSettings
from meeting.manifest import MANIFEST_NAME, FileRef, Manifest
from meeting.settings import load
from meeting.stores import BlobStore

recording = base64.b64decode(DATA["recording"])
manifest = Manifest(
    schema_version=1,
    meeting_id=DATA["meeting_id"],
    title=DATA["title"],
    language="en",
    attendees=DATA["attendees"],
    recording=FileRef(name=DATA["name"], size=len(recording), sha256=DATA["sha256"]),
    attachments=[],
)
settings = load()
container = BlobStore.from_settings(settings).service.get_container_client(settings.incoming_container)
container.upload_blob(
    f"{DATA['meeting_id']}/{DATA['name']}", recording, overwrite=True, content_settings=ContentSettings("audio/wav")
)
container.upload_blob(
    f"{DATA['meeting_id']}/{MANIFEST_NAME}",
    manifest.model_dump_json(indent=2).encode(),
    overwrite=False,
    content_settings=ContentSettings("application/json"),
)
print(f"uploaded {DATA['meeting_id']}: {DATA['name']} ({len(recording) / 1e6:.1f} MB), then {MANIFEST_NAME}")
"""


def program(data: dict, body: str) -> str:
    encoded = base64.b64encode(json.dumps(data).encode()).decode()
    return PREAMBLE.format(data=encoded) + body


def seed(repo: Path) -> str:
    articles = [(p.stem, p.read_text(encoding="utf-8")) for p in sorted((repo / "kb" / "articles").glob("*.md"))]
    lines = (repo / "kb" / "tickets.jsonl").read_text(encoding="utf-8").splitlines()
    tickets = [json.loads(line) for line in lines if line.strip()]
    if not articles or not tickets:
        raise ValueError(f"no knowledge base under {repo}/kb")
    return program({"articles": articles, "tickets": tickets}, SEED)


def upload(repo: Path, recording: Path, meeting_id: str, expect: str) -> str:
    meeting = json.loads((repo / "eval" / "meetings" / f"{expect}.json").read_text(encoding="utf-8"))
    raw = recording.read_bytes()
    data = {
        "meeting_id": meeting_id,
        "title": meeting["title"],
        "attendees": list(meeting["speakers"]),
        "name": recording.name,
        "sha256": hashlib.sha256(raw).hexdigest(),
        "recording": base64.b64encode(raw).decode(),
    }
    return program(data, UPLOAD)


def main(argv: list[str]) -> int:
    try:
        if len(argv) == 2 and argv[0] == "seed":
            sys.stdout.write(seed(Path(argv[1])))
            return 0
        if len(argv) == 5 and argv[0] == "upload":
            sys.stdout.write(upload(Path(argv[1]), Path(argv[2]), argv[3], argv[4]))
            return 0
    except (OSError, ValueError, KeyError) as error:
        print(f"FAIL {error}", file=sys.stderr)
        return 1
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
