"""The voice tenant on the laptop cluster, end to end (D33): the models Job, the pods, their network, one turn.

uv run python scripts/check_voice.py [--context NAME] [--only SECTION] [--evidence docs/evidence/m4-voice.txt]

Needs: the release applied (`./scripts/platform.sh tenant voice`) and its models Job finished.
Sections:
- tenant    the models Job succeeded (it reached Hugging Face: the internet on 443, D31); gateway, stt, tts and the
            chat stand-in available; every running container on a pinned digest from the platform registry (D29)
- network   from the gateway pod: stt, tts and the chat open; the internet, the platform registry, the triage and
            meetings tenants and the API server closed. From the stt pod (no egress): tts and the internet closed
- e2e       through `kubectl port-forward`: tts speaks a fixed Arabic question, the gateway gets it as a recording
            (stt -> chat -> tts): 200, something heard, something answered, a WAV back, with the stage timings
Exit 1 on any FAIL; exit 2, nothing written, when the API server isn't answering (D21). Evidence: no `@`.
"""

import argparse
import base64
import json
import sys
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

import render_tenants
import tenant_check as t

NS = "voice"
QUESTION = "ما هي عاصمة مملكة البحرين؟"  # Project 4's helm test question
GATEWAY_PORT, TTS_PORT = 17080, 17081


def check_tenant(context: str | None) -> list[str]:
    jobs = t.jobs_succeeded(context, NS, "models")
    seen = ", ".join(f"{n} {s}" for n, s in jobs) or "none"
    lines = [t.line(any(s >= 1 for _, s in jobs), "tenant models Job succeeded", "1 succeeded", seen)]
    for name in ("gateway", "stt", "tts", "ollama"):
        seen = t.available(context, NS, name)
        lines.append(t.line(seen == "1/1", f"tenant {name} available", "1/1", seen))
    lines += t.digest_lines(context, NS, render_tenants.image_refs(render_tenants.load_releases()[NS]))
    return lines


def check_network(context: str | None) -> list[str]:
    gateway, stt = t.first_pod(context, NS, "gateway"), t.first_pod(context, NS, "stt")
    if not gateway or not stt:
        return [t.line(False, "network", "a gateway and an stt pod", f"{gateway or 'none'}, {stt or 'none'}")]
    api = t.service_ip(context, "default", "kubernetes")
    triage = t.service_ip(context, "triage", "triage-http") or "10.96.0.250"
    flows = [
        (gateway, "gateway", "stt:8000", "stt", 8000, "open"),
        (gateway, "gateway", "tts:8000", "tts", 8000, "open"),
        (gateway, "gateway", "ollama:11434 (the chat stand-in)", "ollama", 11434, "open"),
        (gateway, "gateway", "internet 1.1.1.1:443 (only the models Job may)", "1.1.1.1", 443, "closed"),
        (gateway, "gateway", "platform registry 192.168.58.90:5000", "192.168.58.90", 5000, "closed"),
        (gateway, "gateway", "triage-http.triage:8080", triage, 8080, "closed"),
        (gateway, "gateway", "meetings' Azurite 192.168.58.113:10000", "192.168.58.113", 10000, "closed"),
        (gateway, "gateway", "kube-api:443", api, 443, "closed"),
        (stt, "stt", "tts:8000", "tts", 8000, "closed"),
        (stt, "stt", "internet 1.1.1.1:443", "1.1.1.1", 443, "closed"),
    ]
    lines = []
    for pod, container, label, host, port, want in flows:
        got = t.probe(context, NS, pod, container, host, port)
        lines.append(t.line(got == want, f"network {container} -> {label}", want, got))
    return lines


def post(url: str, body: bytes, content_type: str, timeout: float = 300) -> tuple[int, bytes, str]:
    request = urllib.request.Request(url, data=body, method="POST", headers={"Content-Type": content_type})  # noqa: S310
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310 - the port-forward
            return response.status, response.read(), response.headers.get("Content-Type", "")
    except urllib.error.HTTPError as error:
        return error.code, error.read(), error.headers.get("Content-Type", "")
    except OSError as error:
        return 0, type(error).__name__.encode(), ""


def multipart(field: str, filename: str, data: bytes, content_type: str) -> tuple[bytes, str]:
    boundary = uuid.uuid4().hex
    head = (
        f'--{boundary}\r\nContent-Disposition: form-data; name="{field}"; filename="{filename}"\r\n'
        f"Content-Type: {content_type}\r\n\r\n"
    ).encode()
    return head + data + f"\r\n--{boundary}--\r\n".encode(), f"multipart/form-data; boundary={boundary}"


def is_wav(audio: bytes) -> bool:
    return audio[:4] == b"RIFF" and audio[8:12] == b"WAVE"


def check_e2e(context: str | None) -> list[str]:
    with (
        t.port_forward(context, NS, "svc/gateway", GATEWAY_PORT, 8080) as gateway,
        t.port_forward(context, NS, "svc/tts", TTS_PORT, 8000) as tts,
    ):
        if not (gateway and tts):
            return [t.line(False, "e2e port-forwards to gateway and tts", "listening", "not listening after 20 s")]
        speech = json.dumps({"input": QUESTION, "response_format": "wav"}).encode()
        status, spoken, _ = post(f"http://127.0.0.1:{TTS_PORT}/v1/audio/speech", speech, "application/json")
        lines = [
            t.line(
                status == 200 and is_wav(spoken),
                "e2e tts spoke the question",
                "200 and a WAV",
                f"{status}, {len(spoken)} bytes",
            )
        ]
        if not lines[0].startswith("OK"):
            return lines
        body, content_type = multipart("file", "question.wav", spoken, "audio/wav")
        began = time.monotonic()
        status, raw, kind = post(f"http://127.0.0.1:{GATEWAY_PORT}/api/turn", body, content_type)
        took = time.monotonic() - began
        answer = json.loads(raw) if kind.startswith("application/json") and raw else {}
        audio = base64.b64decode(answer.get("audio") or "")
        heard, said = t.no_at(answer.get("heard") or ""), t.no_at(answer.get("answer") or "")
        lines += [
            t.line(status == 200, "e2e gateway /api/turn", "200", f"{status} after {took:.1f} s"),
            t.line(bool(heard), "e2e stt heard something", "text", heard[:80] or "nothing"),
            t.line(bool(said), "e2e the chat answered", "text", said[:80] or "nothing"),
            t.line(is_wav(audio), "e2e tts answered with a WAV", "RIFF/WAVE", f"{len(audio)} bytes"),
        ]
        timings = answer.get("timings") or {}
        lines.append(f"     timings: {t.no_at(json.dumps(timings, ensure_ascii=False))}")
        return lines


SECTIONS = {"tenant": check_tenant, "network": check_network, "e2e": check_e2e}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--context", help="kubectl context (default: the current one)")
    parser.add_argument("--only", choices=sorted(SECTIONS), help="run one section")
    parser.add_argument("--evidence", type=Path, help="also write the result to this file")
    args = parser.parse_args()
    return t.run(SECTIONS, args.context, args.only, args.evidence)


if __name__ == "__main__":
    sys.exit(main())
