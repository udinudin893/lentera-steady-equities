"""Sandbox entrypoint: copy the bind receipt to /output/PREDICTED.json.

The live bot runs outside the sandbox (bot.py); nothing else here is scored.
"""
import os
import shutil


def main() -> None:
    src = "/bot/PREDICTED.json" if os.path.exists("/bot/PREDICTED.json") else "PREDICTED.json"
    os.makedirs("/output", exist_ok=True)
    shutil.copyfile(src, "/output/PREDICTED.json")


if __name__ == "__main__":
    main()
