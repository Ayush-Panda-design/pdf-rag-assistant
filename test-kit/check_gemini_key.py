r"""Tests the Gemini key in backend/.env directly against Google. Prints no secrets.

Run from the project folder:  backend\.venv\Scripts\python.exe test-kit\check_gemini_key.py
Make sure you saved backend\.env first. After a good result, recreate the app container.
"""
import json
import pathlib
import re
import urllib.error
import urllib.request

env = {}
for line in pathlib.Path("backend/.env").read_text(encoding="utf-8").splitlines():
    if "=" in line and not line.lstrip().startswith("#"):
        name, _, value = line.partition("=")
        env[name.strip()] = value.split("#")[0].strip().strip("\"'")
key, model = env.get("GEMINI_API_KEY", ""), env.get("GEMINI_MODEL", "")
embed = env.get("GEMINI_EMBEDDING_MODEL", "gemini-embedding-001")
print(f"key length {len(key)}, chat model {model or '(not set)'}, embedding model {embed}")


def call(path: str, body: dict) -> str:
    request = urllib.request.Request(
        "https://generativelanguage.googleapis.com/v1beta/" + path,
        json.dumps(body).encode(),
        {"Content-Type": "application/json", "x-goog-api-key": key},
    )
    try:
        urllib.request.urlopen(request, timeout=30)
        return "OK, works"
    except urllib.error.HTTPError as error:
        detail = json.loads(error.read().decode() or "{}").get("error", {})
        message = str(detail.get("message")).replace(key, "***")
        project = re.search(r"project_number:(\d+)", message)
        where = f" [project {project.group(1)}]" if project else ""
        return f"FAILED {error.code} {detail.get('status')}{where}: {message[:150]}"


print("chat     :", call(f"models/{model}:generateContent", {"contents": [{"parts": [{"text": "Say OK"}]}]}))
print("embedding:", call(f"models/{embed}:embedContent", {"content": {"parts": [{"text": "hi"}]}}))
