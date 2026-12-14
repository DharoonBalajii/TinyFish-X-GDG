"""Delivers DealDost's queued WhatsApp messages (final results of a check, price-drop alerts).

Runs as the hermes user: leases messages from the price service's private endpoint, sends each with
`hermes -p dealdost send` through the running WhatsApp bridge, and acknowledges only what was sent.
An unsent message is leased again after two minutes. Message text is never logged.
"""
import json
import os
import subprocess
import sys
import time
import urllib.request

HOME = os.environ.get("HERMES_PROFILE_HOME", "/home/hermes/.hermes/profiles/dealdost")
HERMES = os.environ.get("HERMES_BIN", "/home/hermes/.local/bin/hermes")
BASE = os.environ.get("DEALDOST_PRIVATE", "http://127.0.0.1:8765")


def secret() -> str:
    for line in open(os.path.join(HOME, ".env")):
        if line.startswith("DEALDOST_MCP_SECRET="):
            return line.split("=", 1)[1].strip()
    sys.exit("DEALDOST_MCP_SECRET missing from the dealdost profile .env")


def post(path: str, body: dict, key: str):
    req = urllib.request.Request(BASE + path, data=json.dumps(body).encode(), method="POST",
                                 headers={"Content-Type": "application/json", "X-DealDost-Secret": key})
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.loads(r.read() or b"null")


def main() -> None:
    key = secret()
    while True:
        try:
            rows = post("/internal/alerts/lease", {}, key) or []
        except Exception as e:
            print(f"lease failed: {e!r}", flush=True)
            time.sleep(10)
            continue
        sent = []
        for r in rows:
            target = r["chat_id"]                      # "whatsapp:<jid>", stamped by the identity plugin
            if target == "discord":                    # operator note: default profile's Discord home channel
                env = {**os.environ, "HERMES_HOME": "/home/hermes/.hermes"}
                p = subprocess.run([HERMES, "send", "-q", "--to", "discord", "--file", "-"], input=r["message"],
                                   text=True, capture_output=True, timeout=60, env=env)
                if p.returncode == 0:
                    sent.append(r["id"])
                    print(f"sent operator note {r['id']} to discord", flush=True)
                else:
                    print(f"discord note {r['id']} failed: exit {p.returncode}: {p.stderr.strip()[-200:]}", flush=True)
                continue
            if not target.startswith("whatsapp:"):
                print(f"skip alert {r['id']}: not a WhatsApp chat", flush=True)
                sent.append(r["id"])
                continue
            p = subprocess.run([HERMES, "-p", "dealdost", "send", "-q", "--to", target, "--file", "-"],
                               input=r["message"], text=True, capture_output=True, timeout=60)
            if p.returncode == 0:
                sent.append(r["id"])
                print(f"sent alert {r['id']}", flush=True)
            else:
                print(f"send failed for alert {r['id']}: exit {p.returncode}: {p.stderr.strip()[-200:]}", flush=True)
        if sent:
            try:
                post("/internal/alerts/ack", {"ids": sent}, key)
            except Exception as e:
                print(f"ack failed: {e!r}", flush=True)
        time.sleep(4 if rows else 6)


if __name__ == "__main__":
    main()
