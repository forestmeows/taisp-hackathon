"""scripts/try_ai.py — test the AI without the bot. Owner: Dev 1.
Run with: python -m scripts.try_ai samples/<file>"""

import sys


def main() -> None:
    """Read a sample (image or .txt), run extract(), print the ExtractedItem."""
    # TODO (Dev 1)
    if len(sys.argv) < 2:
        print("Usage: python -m scripts.try_ai samples/<file>")
        return
    raise NotImplementedError("TODO: Dev 1")


if __name__ == "__main__":
    main()
