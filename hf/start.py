"""Start the server without leaving the token where sandboxed programs could read it.

They run under the same user and can see this process's environment, so only the
token's SHA-256 is kept, and the process is replaced to drop the original.
"""
import hashlib
import os
import sys

token = os.environ.pop("MATRIX_LAB_KEY", "").strip()
if token:
    if len(token) < 24:
        sys.exit("MATRIX_LAB_KEY is too short: use at least 24 random characters.")
    os.environ["MATRIX_LAB_KEY_SHA256"] = hashlib.sha256(token.encode()).hexdigest()
os.execvp(sys.executable, [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0",
                           "--port", os.environ.get("PORT", "7860")])
